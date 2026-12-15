"""Picks the next step from the case alone.

The rules engine says what is still missing on the label; after that the plan follows the
go-live path: label approval (G1) -> price (G2) -> where she may sell -> ONDC listing check ->
submission (G3). Every approval key is a content hash, so any later change asks again.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from types import MappingProxyType

from angatlo.agent.draft import contains_line, day_month_year, listing_facts, merge, mrp_of, product_of
from angatlo.agent.events import (
    Button,
    Command,
    OpenHandoff,
    RecordBatch,
    RenderLabel,
    Say,
    SubmitListing,
    ValidateListing,
)
from angatlo.agent.hashing import content_hash, short
from angatlo.agent.messages import topic
from angatlo.agent.policy import Policy
from angatlo.agent.questions import (
    CATEGORY_QUESTION,
    LABEL_QUESTIONS,
    PRICE_QUESTIONS,
    QUESTIONS,
    RADIUS_QUESTIONS,
    Question,
)
from angatlo.agent.state import Case, Source, Stage, with_fact, without_facts
from angatlo.channels import freshness
from angatlo.costing import CostInputs, CostSheet, cost_sheet
from angatlo.models import Finding, LabelReading, Product, Status
from angatlo.areas import state_named
from angatlo.registration import (
    LOWEST_GST_GOODS_THRESHOLD_RUPEES,
    FssaiTier,
    GstRoute,
    fssai_tier,
    gst_route,
)
from angatlo.rules.allergens import detect_allergen_groups
from angatlo.rules.printed_dates import exact_printed_date, printed_date
from angatlo.rules.items import ITEM_KEYS, READING_FIELD_ITEMS
from angatlo.rules.label_rules import check_label

FSSAI_DIGITS = 14
CHECKED_NUMBER = "fssai_checked"  # the FSSAI number a helper checked on FoSCoS: fssai_verified holds for it only
VERIFY_FSSAI = "verify_fssai"
NOT_DIGITS = re.compile(r"\D")
GAP = (Status.MISSING, Status.UNCLEAR)
# The fields of a reading that make up each part of her label.
_FIELDS_OF = MappingProxyType({key: tuple(name for name, item in READING_FIELD_ITEMS.items() if item == key)
                               for key in ITEM_KEYS})


@dataclass(frozen=True)
class StepResult:
    case: Case
    commands: tuple[Command, ...] = ()


# ---------- small builders ----------

def money(value: Decimal) -> str:
    return f"{value:.2f}"


def to_decimal(value: str | None) -> Decimal | None:
    try:
        return Decimal(value) if value else None
    except InvalidOperation:
        return None


def consent_say(policy: Policy) -> Say:
    return Say("welcome_consent", buttons=(Button(f"G0:yes:{policy.consent_version}", "btn_yes"),
                                           Button("G0:no", "btn_no")))


def question_say(case: Case, question: Question, policy: Policy) -> Say:
    buttons = tuple(Button(question.button_id(c), c.title) for c in question.choices)
    params: dict[str, str] = {}
    if question.id == "q_storage":
        params = {"storage": policy.default_storage}
    elif question.id == "q_allergens":
        groups = allergen_groups(case)
        params = {"groups": ", ".join(sorted(groups)), "line": contains_line(groups)}
    return Say(question.prompt, MappingProxyType(params), buttons)


def allergen_groups(case: Case) -> frozenset[str]:
    return detect_allergen_groups(merge(case).ingredients)


def printed_answer(case: Case, question: Question) -> str | None:
    """The answer her label already shows, for her yes instead of her typing it: her FSSAI number, when the reader
    read all 14 digits and only the logo is missing (live run, 4 Dec). None once she has given it herself."""
    if question.id != "q_fssai" or case.fact("fssai_number") is not None:
        return None
    number = NOT_DIGITS.sub("", merge(case).fssai_number)
    return number if len(number) == FSSAI_DIGITS else None


def printed_say(number: str) -> Say:
    """"Your label shows FSSAI number ... Is that your number?", answered as a read-back: Yes saves it as hers."""
    return Say("fssai_on_label", MappingProxyType({"number": number}), readback_buttons("q_fssai", number, "btn_yes"))


def readback_buttons(question_id: str, value: str, yes_title: str = "btn_correct") -> tuple[Button, Button]:
    """Yes and Change for one read-back, tied to the answer it reads back (readback_tag)."""
    tag = readback_tag(question_id, value)
    return Button(f"RB:yes:{tag}", yes_title), Button(f"RB:no:{tag}", "btn_change")


def readback_tag(question_id: str | None, value: str | None) -> str:
    """The answer a read-back's buttons belong to, so Correct on an older read-back (still tappable in her chat)
    never confirms an answer she has not seen read back (CodeRabbit, 5 Dec)."""
    return short(content_hash("readback", question_id, value))


def ask(case: Case, question_id: str, policy: Policy, before: tuple[Command, ...] = (),
        offer_printed: bool = True) -> StepResult:
    """Ask her a question; one her label already answers is offered for her yes (printed_answer), unless she has
    just said that answer is not hers (`offer_printed` False)."""
    asked = replace(case, stage=Stage.ASKING, pending=question_id, proposed=None, misreads=0)
    question = QUESTIONS[question_id]
    printed = printed_answer(asked, question) if offer_printed else None
    if printed is not None:
        return StepResult(replace(asked, proposed=printed), (*before, printed_say(printed)))
    return StepResult(asked, (*before, question_say(asked, question, policy)))


def handoff(case: Case, kind: str, detail: dict[str, str], before: tuple[Command, ...] = ()) -> StepResult:
    waiting = replace(case, stage=Stage.WAITING, pending=None, proposed=None,
                      open_handoffs=case.open_handoffs | {kind})
    return StepResult(waiting, (*before, OpenHandoff(kind, MappingProxyType(detail)),
                                Say("helper_takes_over", MappingProxyType({"topic": topic(kind)}))))


def label_review(case: Case) -> StepResult:
    buttons = (Button(f"G1:{short(case.label_hash or '')}", "btn_approve_label"), Button("CHANGE:label", "btn_change"))
    return StepResult(replace(case, stage=Stage.LABEL_REVIEW, pending=None), (Say("label_ready", buttons=buttons),))


# ---------- keys that bind approvals to content ----------

def label_hash(case: Case) -> str | None:
    product = product_of(case)
    return content_hash(merge(case), product) if product else None


def price_key(case: Case) -> str:
    return short(content_hash(label_hash(case), case.fact("unit_cost"), case.fact("selling_price")))


def submit_key(case: Case) -> str:
    return content_hash(case.case_id, label_hash(case), listing_facts(case))


# ---------- the label part of the plan ----------

def _gaps(findings: tuple[Finding, ...]) -> tuple[Finding, ...]:
    return tuple(f for f in findings if f.status in GAP)


def _with_a_helper(case: Case, questions: tuple[str, ...]) -> bool:
    """She chose a helper for one of these questions (such as "I have one" for a lab report), and the helper's
    task is still open. A choice that opens a task leaves no answer, so without this check another task's
    close would ask her the same question again."""
    return any(choice.handoff in case.open_handoffs
               for question_id in questions for choice in QUESTIONS[question_id].choices if choice.handoff)


def _next_label_question(case: Case, findings: tuple[Finding, ...]) -> str | None:
    for finding in _gaps(findings):
        questions = LABEL_QUESTIONS.get(finding.key, ())
        if _with_a_helper(case, questions):
            continue  # a helper is working on this part of her label
        for question_id in questions:
            if case.fact(QUESTIONS[question_id].field) is None:
                return question_id
    return None


def _stuck_item(case: Case, findings: tuple[Finding, ...]) -> str | None:
    """A gap whose questions are all answered but which still fails: a person must look."""
    for finding in _gaps(findings):
        questions = LABEL_QUESTIONS.get(finding.key, ())
        if questions and all(case.fact(QUESTIONS[q].field) is not None for q in questions):
            return finding.key
    return None


def _unreadable_gaps(case: Case, findings: tuple[Finding, ...]) -> tuple[Finding, ...]:
    unreadable = set(case.reading.unreadable) if case.reading else set()
    return tuple(f for f in _gaps(findings) if f.key in unreadable)


def _still_unreadable(case: Case, merged: LabelReading) -> tuple[str, ...]:
    """The parts the reader could not fully read that still show some of what it half-read: a field her answers
    have not replaced. A part goes once they have, or once all its questions are answered. A part with nothing
    read is simply missing, as before, and one with nothing to ask (the language) never stays: her label always
    carries English."""
    if case.reading is None:
        return ()
    as_read = merge(replace(case, facts=MappingProxyType({})))  # the photo alone, tidied as her label is

    def half_read(key: str) -> bool:
        if all(case.fact(QUESTIONS[q].field) is not None for q in LABEL_QUESTIONS.get(key, ())):
            return False
        return any(getattr(as_read, name) and getattr(merged, name) == getattr(as_read, name)
                   for name in _FIELDS_OF.get(key, ()))

    return tuple(key for key in case.reading.unreadable if half_read(key))


def _findings(case: Case, merged: LabelReading, product: Product) -> tuple[Finding, ...]:
    """The corrected label checked with what is still half-read kept unreadable, so a part read only in half (a
    use-by read as "BB 12/") never passes on the half that was read: it is a retake, then a question (code review,
    6 Dec). Her corrected label itself, and so its hash, leaves the unreadable parts out, as before."""
    return check_label(replace(merged, unreadable=_still_unreadable(case, merged)), product)


def _open_fssai_check(case: Case, merged: LabelReading) -> tuple[Case, tuple[Command, ...]]:
    """A café helper checks every FSSAI number on FoSCoS before the label is printed. What FoSCoS said holds only
    for the number checked (CHECKED_NUMBER): a number she gives after it is checked again (live run, 4 Dec), and
    so is hers when a check was closed without saying which number it checked, as before 4 Dec."""
    kind = VERIFY_FSSAI
    number = NOT_DIGITS.sub("", merged.fssai_number)
    if len(number) != FSSAI_DIGITS:
        return case, ()
    if kind in case.done_handoffs and case.fact(CHECKED_NUMBER) != number:
        stale = without_facts(case, ("fssai_verified", CHECKED_NUMBER))
        case = replace(stale, done_handoffs=stale.done_handoffs - {kind})
    if kind in case.open_handoffs | case.done_handoffs:
        return case, ()
    opened = replace(case, open_handoffs=case.open_handoffs | {kind})
    return opened, (OpenHandoff(kind, MappingProxyType({"number": number})),)


def _render(case: Case, merged: LabelReading, product: Product, full_hash: str,
            before: tuple[Command, ...]) -> StepResult:
    rendering = replace(case, stage=Stage.RENDERING, pending=None, label_hash=full_hash, label_png=None, label_pdf=None)
    return StepResult(rendering, (*before, RenderLabel(merged, product, full_hash), Say("rendering")))


def _is_made(case: Case, full_hash: str) -> bool:
    """Her label of this version was really rendered: its hash is kept before rendering starts, so the hash
    alone proves nothing (BUG-01). Only the two files a successful render leaves count."""
    return case.label_hash == full_hash and bool(case.label_png) and bool(case.label_pdf)


def advance(case: Case, policy: Policy) -> StepResult:
    """Decide what to do next. Called after every change to the case."""
    product = product_of(case)
    if product is None:
        return ask(case, CATEGORY_QUESTION, policy)
    merged = merge(case)
    findings = _findings(case, merged, product)
    unreadable = _unreadable_gaps(case, findings)
    if unreadable and case.retakes < policy.max_retakes:
        items = ", ".join(f.label for f in unreadable)
        retake = replace(case, stage=Stage.PHOTOS, pending=None, retakes=case.retakes + 1,
                         photo_ids=())  # only her new photos are read, then laid over this reading
        return StepResult(retake, (Say("retake_parts", MappingProxyType({"items": items})),))
    case, opened = _open_fssai_check(case, merged)
    question = _next_label_question(case, findings)
    if question:
        return ask(case, question, policy, opened)
    stuck = _stuck_item(case, findings)
    if stuck:
        return handoff(case, f"resolve:{stuck}", {"item": stuck}, opened)
    if case.open_handoffs:
        first = sorted(case.open_handoffs)[0]
        waiting = replace(case, stage=Stage.WAITING, pending=None)
        return StepResult(waiting, (*opened, Say("waiting", MappingProxyType({"topic": topic(first)}))))
    if case.fact("fssai_verified") == "no":
        return handoff(case, "register_fssai", {"number": merged.fssai_number}, (*opened, Say("register_fssai_steps")))
    full_hash = content_hash(merged, product)
    if f"G1:{short(full_hash)}" not in case.approvals:
        if _is_made(case, full_hash):
            return label_review(case)
        return _render(case, merged, product, full_hash, opened)
    return _after_label(case, policy)


# ---------- price, where to sell, listing ----------

def _sheet(case: Case, policy: Policy) -> CostSheet | None:
    unit_cost, price = to_decimal(case.fact("unit_cost")), to_decimal(case.fact("selling_price"))
    if unit_cost is None or price is None:
        return None
    return cost_sheet(CostInputs(units=1, ingredients=unit_cost, courier_per_unit=policy.courier_per_unit,
                                 commission_pct=policy.commission_pct, her_price=price))


def _price_step(case: Case, policy: Policy) -> StepResult | None:
    for question_id in PRICE_QUESTIONS:
        if to_decimal(case.fact(QUESTIONS[question_id].field)) is None:
            return ask(without_facts(case, (QUESTIONS[question_id].field,)), question_id, policy)
    sheet = _sheet(case, policy)
    price = to_decimal(case.fact("selling_price")) or Decimal("0")
    mrp = to_decimal(mrp_of(case))
    if sheet is not None and mrp is not None and sheet.floor_price > mrp:  # no price is both safe and allowed
        warn = Say("mrp_below_floor", MappingProxyType({"floor": money(sheet.floor_price), "mrp": money(mrp)}))
        return ask(without_facts(case, ("selling_price", "mrp")), "q_mrp", policy, (warn,))
    if sheet is None or sheet.below_cost:
        floor = money(sheet.floor_price) if sheet else "?"
        warn = Say("price_below_floor", MappingProxyType({"price": money(price), "floor": floor}))
        return ask(without_facts(case, ("selling_price",)), "q_selling_price", policy, (warn,))
    if mrp is not None and price > mrp:  # a seller app refuses it, and she may not sell above her MRP (BUG-17)
        warn = Say("price_above_mrp", MappingProxyType({"price": money(price), "mrp": money(mrp)}))
        return ask(without_facts(case, ("selling_price",)), "q_selling_price", policy, (warn,))
    if f"G2:{price_key(case)}" in case.approvals:
        return None
    params = {"unit_cost": money(sheet.unit_cost), "commission": str(policy.commission_pct),
              "floor": money(sheet.floor_price), "price": money(price)}
    message = "price_review"
    if policy.courier_per_unit > 0:  # name a courier cost only when the lowest safe price counts one
        message, params = "price_review_courier", {**params, "courier": money(policy.courier_per_unit)}
    buttons = (Button(f"G2:{price_key(case)}", "btn_use_price"), Button("CHANGE:price", "btn_change"))
    review = replace(case, stage=Stage.PRICE_REVIEW, pending=None)
    return StepResult(review, (Say(message, MappingProxyType(params), buttons),))


def _state_in(address: str) -> str | None:
    """The State her address names, as India Post spells it; None when no part of it is one (never guessed)."""
    for part in re.split(r"[,\n]", address):
        found = state_named(re.sub(r"[\d\-]+", " ", part).strip())
        if found:
            return found
    return None


def _where_to_sell(case: Case) -> tuple[Case, tuple[Command, ...]] | StepResult:
    sales = int(to_decimal(case.fact("annual_sales")) or 0)
    tier = fssai_tier(annual_turnover_rupees=sales)
    if tier.tier == FssaiTier.LICENCE and "fssai_licence" not in case.done_handoffs:
        return handoff(case, "fssai_licence", {"annual_sales": str(sales)}, (Say("fssai_licence_needed"),))
    state = _state_in(merge(case).address_text)
    gst = gst_route(annual_turnover_rupees=sales, sells_to_other_states=case.fact("sells_other_states") == "yes",
                    gst_registered=case.fact("gst_registered") == "yes", state=state)
    wants_other_states = case.fact("sells_other_states") == "yes"
    # Registration only allows the wider area; it never widens what she chose (BUG-12).
    radius = "india" if gst.route == GstRoute.REGISTERED and wants_other_states else "state"
    if case.fact("radius") == radius:
        return case, ()
    said = "radius_registered_state" if gst.route == GstRoute.REGISTERED and not wants_other_states \
        else f"radius_{gst.code.value}"
    # Her State is not on her address, and the lower limit of some States could change what she was just told (BUG-13).
    unsure = (Say("gst_state_unknown"),) if (state is None and gst.route == GstRoute.ENROL_WITH_PAN
                                             and sales > LOWEST_GST_GOODS_THRESHOLD_RUPEES) else ()
    return with_fact(case, "radius", radius, Source.ANGATLO), (Say(said), *unsure)


def _listing_summary(case: Case) -> Mapping[str, str]:
    """What she approves at the last step, in her words: the listing she is about to submit (BUG-14)."""
    facts = listing_facts(case)
    mrp, price = (money(to_decimal(facts[name]) or Decimal("0")) for name in ("mrp", "price"))  # as in her price review
    return MappingProxyType({
        "name": facts["common_name"], "quantity": facts["net_quantity"], "mrp": mrp, "price": price,
        "fssai": facts["fssai_number"], "batch": facts["batch"] or "not given",
        "where": "all of India" if facts["radius"] == "india" else "your own state"})


def _after_label(case: Case, policy: Policy) -> StepResult:
    price_step = _price_step(case, policy)
    if price_step:
        return price_step
    for question_id in RADIUS_QUESTIONS:
        if case.fact(QUESTIONS[question_id].field) is None:
            return ask(case, question_id, policy)
    where = _where_to_sell(case)
    if isinstance(where, StepResult):
        return where
    case, said = where
    key = submit_key(case)
    if case.validated_key != key:
        validating = replace(case, stage=Stage.VALIDATING, pending=None)
        return StepResult(validating, (*said, Say("checking_listing"),
                                       ValidateListing(MappingProxyType(listing_facts(case)))))
    if f"G3:{short(key)}" not in case.approvals:
        buttons = (Button(f"G3:{short(key)}", "btn_submit"), Button("LATER", "btn_later"))
        return StepResult(replace(case, stage=Stage.SUBMIT_REVIEW, pending=None),
                          (*said, Say("listing_passes", _listing_summary(case), buttons)))
    if case.submission_ref is None:
        # Approved but not yet confirmed: send it (again) under the same key, so a retry never lists it twice (BUG-05).
        return StepResult(replace(case, stage=Stage.SUBMITTING),
                          (SubmitListing(key, MappingProxyType(listing_facts(case))), Say("submitting")))
    return StepResult(replace(case, stage=Stage.SUBMITTED),
                      (Say("submitted", MappingProxyType({"reference": case.submission_ref})),))


# ---------- her batch ----------

def batch_of(case: Case) -> RecordBatch | None:
    """Her batch as her label prints it: its number, its packing date and the days until its use-by date, each from her
    answers or from her own pack. None until all are there: of a date that names only a month, no day is invented
    (BUG-06)."""
    merged = merge(case)
    batch, packed = merged.batch.strip(), exact_printed_date(merged.mfg_or_pack_date)
    use_by = exact_printed_date(merged.use_by_or_expiry)
    if not batch or packed is None or use_by is None or use_by <= packed:
        return None
    return RecordBatch(batch, packed.isoformat(), (use_by - packed).days, case.label_hash or "")


@dataclass(frozen=True)
class _Span:
    """A date of her batch: its first and last day, which are one day unless only a month is printed ("10/2026")."""

    first: date
    last: date

    @property
    def words(self) -> str:
        """As a label prints it; for a month alone, the month: a day is never invented (BUG-06)."""
        return day_month_year(self.first) if self.first == self.last else self.first.strftime("%m/%Y")


def dates_problem(case: Case, today: date, as_printed: bool = False) -> Say | None:
    """Her batch's dates cannot make a batch she may label: one packed after today is a plan, and one already past
    its use-by date cannot be sold (BUG-07). By default these are her answers, while she gives them: her old pack's
    use-by date says nothing about a batch she packs now. `as_printed` takes the dates her new label prints, hers or
    else her own pack's, as when she approves it (CodeRabbit on #16). None when they are fine or not known. A month
    with no day counts only when all of it is still to come, or is past."""
    packed, use_by = _printed_dates(case) if as_printed else _answered_dates(case)
    if packed is not None and packed.first > today:
        return Say("dates_in_future", MappingProxyType({"packed": packed.words}))
    if use_by is None or use_by.last >= today:
        return None
    if packed is None or packed.first != packed.last or use_by.first != use_by.last or use_by.first <= packed.first:
        return Say("use_by_passed", MappingProxyType({"use_by": use_by.words}))  # its shelf life in days is not known
    return Say("dates_expired", MappingProxyType({
        "packed": packed.words, "days": str((use_by.first - packed.first).days), "use_by": use_by.words}))


def _answered_dates(case: Case) -> tuple[_Span | None, _Span | None]:
    try:
        packed = date.fromisoformat(case.fact("packing_date") or "")
    except ValueError:
        return None, None
    days = case.fact("shelf_life_days") or ""
    if not days.isdecimal() or int(days) < 1:
        return _Span(packed, packed), None
    try:
        use_by = packed + timedelta(days=int(days))
    except OverflowError:
        return _Span(packed, packed), None
    return _Span(packed, packed), _Span(use_by, use_by)


def _printed_dates(case: Case) -> tuple[_Span | None, _Span | None]:
    try:
        merged = merge(case)
    except OverflowError:  # a shelf life of millions of days: there is no use-by date to check
        return None, None
    return _printed_span(merged.mfg_or_pack_date), _printed_span(merged.use_by_or_expiry)


def _printed_span(text: str) -> _Span | None:
    first, last = printed_date(text), printed_date(text, last_day=True)
    return _Span(first, last) if first is not None and last is not None else None


def freshness_say(case: Case) -> tuple[Say, ...]:
    """Until when she may sell her batch herself, and until when online orders of it must reach buyers
    (channels.py). Nothing while her batch or its dates are not known."""
    kept = batch_of(case)
    if kept is None:
        return ()
    try:
        dates = freshness(date.fromisoformat(kept.packed_on), kept.shelf_life_days)
    except ValueError:
        return ()
    return (Say("freshness", MappingProxyType({"batch": kept.batch, "use_by": day_month_year(dates.use_by),
                                               "online_by": day_month_year(dates.online_by)})),)


def summary_counts(case: Case) -> dict[str, str]:
    """Counts for the first summary, before she has said what the product is. A part the reader could not
    read counts as not clear, never as missing: it may well be on her label, and the next message asks her
    for a clearer photo of it."""
    product = product_of(case) or Product(name="", category="other")
    findings = _findings(case, merge(case), product)
    unread = {f.key for f in _unreadable_gaps(case, findings)}
    missing = sum(f.status == Status.MISSING and f.key not in unread for f in findings)
    unclear = sum(f.status == Status.UNCLEAR or f.key in unread for f in findings)
    return {"total": str(len(findings)), "fine": str(len(findings) - missing - unclear),
            "missing": str(missing), "unclear": str(unclear)}
