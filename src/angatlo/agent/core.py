"""The decision core: `step(case, event, now) -> StepResult`. Pure: no network, disk or clock.

Each stage has a small handler. Handlers record what happened and then let the planner pick
the next step, so the rules engine (not the conversation code) decides what is still missing.
Gates G0 to G3 accept only a button tap whose id matches the current content hash; a spoken
"yes" at a gate just repeats the buttons.
"""
from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import replace
from datetime import date, datetime, timedelta
from types import MappingProxyType

from angatlo.agent.draft import contains_line, listing_facts
from angatlo.agent.events import (
    BatchNotSaved,
    Button,
    ButtonIn,
    Event,
    HelperResolved,
    Intent,
    LabelNotSent,
    LabelRead,
    NewChat,
    PhotoIn,
    Purge,
    ReadFailed,
    ReadLabel,
    Rendered,
    RenderFailed,
    Say,
    SendLabel,
    StartTimer,
    SubmitFailed,
    SubmitListing,
    Submitted,
    TextIn,
    TimerFired,
    Validated,
    ValidateListing,
    ValidatorDown,
)
from angatlo.agent.hashing import short
from angatlo.agent.india_time import india_date, india_time
from angatlo.agent.messages import GUIDE, topic
from angatlo.agent.planner import (
    CHECKED_NUMBER,
    VERIFY_FSSAI,
    StepResult,
    advance,
    allergen_groups,
    ask,
    batch_of,
    consent_say,
    dates_problem,
    freshness_say,
    handoff,
    label_review,
    price_key,
    printed_answer,
    printed_say,
    question_say,
    readback_buttons,
    readback_tag,
    submit_key,
    summary_counts,
)
from angatlo.agent.policy import DEFAULT_POLICY, Policy
from angatlo.agent.readings import combine_readings
from angatlo.agent.questions import NO_FSSAI, QUESTIONS, Choice, Kind, Question
from angatlo.agent.state import Case, Source, Stage, with_fact, without_facts
from angatlo.models import LabelReading

PHOTOS_SETTLED = "photos_settled"
VALIDATE_RETRY = "validate_retry"
TIMER_STAGES = MappingProxyType({PHOTOS_SETTLED: Stage.PHOTOS, VALIDATE_RETRY: Stage.VALIDATING})  # where each is wanted
BATCH_CODES = MappingProxyType({"spice_mix": "SP", "pickle": "PK", "snack": "SN"})
READBACK_UNITS = MappingProxyType({
    "shelf_life_days": "{} days",  # she may have said months: show the days
    "mrp": "₹{}", "unit_cost": "₹{}", "selling_price": "₹{}", "annual_sales": "₹{}",
})
FIRST_CONTACT = (Stage.NEW, Stage.CLOSED)  # she has not agreed to start, or said no: she gets the guide first

# Validator error fields -> the facts to ask for again.
LISTING_ERROR_FACTS = (
    ("nutritional_info", ("nutrition",)),
    ("brand_owner_FSSAI_license_no", ("fssai_number", "fssai_verified", CHECKED_NUMBER)),
    ("month_year_of_manufacture_packing_import", ("packing_date",)),
    ("net_quantity", ("net_quantity",)),
    ("contact_details_consumer_care", ("consumer_care",)),
    ("manufacturer_or_packer", ("maker_address",)),
    ("common_or_generic_name", ("food_name",)),
    ("veg_mark", ("veg_mark",)),
)

DATE_FACTS = ("packing_date", "shelf_life_days")  # the two facts that make her batch's dates

Handler = Callable[[Case, Event, datetime, Policy], StepResult]


def _say(message: str, **params: str) -> Say:
    return Say(message, MappingProxyType(params))


# ---------- resending the current prompt (stale buttons, spoken "yes" at a gate) ----------

def _first_contact(case: Case, policy: Policy) -> StepResult:
    """How Angatlo works, then the consent question. For her first message, and for her first since she said
    no at the start: a case closed that way holds nothing of hers, so it just asks again."""
    return StepResult(replace(case, stage=Stage.CONSENT), (_say(GUIDE), consent_say(policy)))


def resend(case: Case, policy: Policy) -> StepResult:
    if case.stage in FIRST_CONTACT:
        return _first_contact(case, policy)
    if case.stage == Stage.CONSENT:
        return StepResult(case, (consent_say(policy),))
    if case.stage == Stage.ASKING and case.pending:
        if case.proposed is not None:
            return StepResult(case, (_waiting_readback(case, QUESTIONS[case.pending], case.proposed),))
        return StepResult(case, (question_say(case, QUESTIONS[case.pending], policy),))
    if case.stage == Stage.LABEL_REVIEW:
        return label_review(case)
    if case.stage in (Stage.PRICE_REVIEW, Stage.SUBMIT_REVIEW, Stage.SUBMITTING):  # submitting: sent again, same key
        return advance(case, policy)
    fixed = {Stage.PHOTOS: "ask_photos", Stage.READING: "reading", Stage.RENDERING: "rendering",
             Stage.VALIDATING: "checking_listing"}
    if case.stage in fixed:
        return StepResult(case, (_say(fixed[case.stage]),))
    if case.stage == Stage.SUBMITTED:
        return StepResult(case, (_say("submitted", reference=case.submission_ref or ""),))
    first = sorted(case.open_handoffs)[0] if case.open_handoffs else "maker_asked"
    return StepResult(case, (_say("waiting", topic=topic(first)),))


def _reprompt(case: Case, now: datetime, policy: Policy) -> StepResult:
    """Her current prompt again, for a message that does not move her case on. A burst of them (photos
    sent while a helper works, stickers) is answered once: a message that comes before the quiet window
    ends goes unanswered and keeps the window open."""
    quiet = replace(case, quiet_until=now + timedelta(seconds=policy.burst_seconds))
    if case.quiet_until is not None and now < case.quiet_until:
        return StepResult(quiet, ())
    return resend(quiet, policy)


# ---------- requests that work in any stage ----------

def _closed(case: Case) -> Case:
    return Case(case_id=case.case_id, maker_id=case.maker_id, stage=Stage.CLOSED, language=case.language)


def _purge(case: Case) -> StepResult:
    return StepResult(_closed(case), (Purge(), _say("deleted")))  # the goodbye still goes out in her language


def _helper_resolved(case: Case, event: HelperResolved, policy: Policy) -> StepResult:
    if event.kind not in case.open_handoffs:
        return StepResult(case, ())  # already resolved, or never opened: a double submit changes nothing
    updated = case
    for name, value in event.facts.items():
        updated = with_fact(updated, name, value, Source.HELPER)
    updated = replace(updated, open_handoffs=updated.open_handoffs - {event.kind},
                      done_handoffs=updated.done_handoffs | {event.kind})
    if event.kind == "unreadable_label":
        retry = replace(updated, stage=Stage.PHOTOS, photo_ids=(), read_failures=0)
        return StepResult(retry, (_say("ask_photos"),))
    if updated.stage == Stage.WAITING:
        return advance(updated, policy)
    return StepResult(updated, ())


def _batch_not_saved(case: Case) -> StepResult:
    """Her approval was not kept, because her batch could not be saved (BUG-03): the label waits for her yes again,
    and she is told, so the case never goes on without the record. The helper tasks open before her approval stay
    open; the engine has already put the case back to then, without any that the skipped step would have opened."""
    reopened = replace(case, approvals=case.approvals - {f"G1:{short(case.label_hash or '')}"}, proposed=None)
    review = label_review(reopened)
    return StepResult(review.case, (_say("batch_not_saved"), *review.commands))


def _global(case: Case, event: Event, policy: Policy) -> StepResult | None:
    if isinstance(event, BatchNotSaved):
        return _batch_not_saved(case)
    if isinstance(event, HelperResolved):
        return _helper_resolved(case, event, policy)
    if isinstance(event, NewChat):
        return StepResult(_closed(case), (Purge(),))
    if isinstance(event, TimerFired) and TIMER_STAGES.get(event.name) != case.stage:
        return StepResult(case, ())  # set in an earlier stage and she has moved on: nothing to say
    if isinstance(event, TextIn) and event.intent == Intent.HELP:
        again = resend(case, policy)
        if case.stage in FIRST_CONTACT:  # the guide goes out with the consent question anyway
            return again
        return StepResult(again.case, (_say(GUIDE), *again.commands))
    if isinstance(event, TextIn) and event.intent == Intent.START:
        return resend(case, policy)
    if isinstance(event, TextIn) and event.intent == Intent.DELETE:
        buttons = (Button("DEL:yes", "btn_delete"), Button("DEL:no", "btn_keep"))
        return StepResult(case, (Say("confirm_delete", buttons=buttons),))
    if isinstance(event, ButtonIn) and event.button_id == "DEL:yes":
        return _purge(case)
    if isinstance(event, ButtonIn) and event.button_id == "DEL:no":
        again = resend(case, policy)
        return StepResult(again.case, (_say("kept"), *again.commands))
    if isinstance(event, TextIn) and event.intent == Intent.HUMAN:
        opened = replace(case, open_handoffs=case.open_handoffs | {"maker_asked"})
        return StepResult(opened, (handoff(case, "maker_asked", {}).commands[0], _say("human_requested")))
    return None


# ---------- stage handlers ----------

def _new(case: Case, event: Event, now: datetime, policy: Policy) -> StepResult:
    return _first_contact(case, policy)  # whatever she sent: a photo before she agrees is not kept


def _consent(case: Case, event: Event, now: datetime, policy: Policy) -> StepResult:
    if isinstance(event, ButtonIn) and event.button_id == f"G0:yes:{policy.consent_version}":
        agreed = replace(case, stage=Stage.PHOTOS, consent_version=policy.consent_version)
        return StepResult(agreed, (_say("ask_photos"),))
    if isinstance(event, ButtonIn) and event.button_id == "G0:no":
        return StepResult(replace(case, stage=Stage.CLOSED), (_say("goodbye"),))
    return _reprompt(case, now, policy)


def _photos(case: Case, event: Event, now: datetime, policy: Policy) -> StepResult:
    if isinstance(event, PhotoIn) and event.problem:
        return StepResult(case, (_say("photo_problem", problem=event.problem),))
    if isinstance(event, PhotoIn):
        added = replace(case, photo_ids=(*case.photo_ids, event.media_id))
        return StepResult(added, (StartTimer(PHOTOS_SETTLED, policy.photo_debounce_seconds),))
    if isinstance(event, TimerFired) and event.name == PHOTOS_SETTLED and case.photo_ids:
        reading = replace(case, stage=Stage.READING, read_failures=0)
        return StepResult(reading, (_say("reading"), ReadLabel(case.photo_ids)))  # she hears it before the wait
    if isinstance(event, TextIn) and case.photo_ids:  # a word sent with her photos: they are read in a moment
        return StepResult(case, ())
    return _reprompt(case, now, policy)


def _reading(case: Case, event: Event, now: datetime, policy: Policy) -> StepResult:
    if isinstance(event, LabelRead):
        read = replace(case, reading=event.reading if case.reading is None else
                       combine_readings(case.reading, event.reading))  # a retake fills only what was unreadable
        planned = advance(read, policy)
        return StepResult(planned.case, (Say("summary", MappingProxyType(summary_counts(read))), *planned.commands))
    if isinstance(event, ReadFailed):
        if event.budget:  # the AI may not spend more now, so a person reads it at once, and she is told why
            detail = {"photos": str(len(case.photo_ids)), "budget": event.budget}
            return handoff(case, "unreadable_label", detail, before=(Say("ai_budget_used"),))
        failures = case.read_failures + 1
        if failures < policy.max_read_failures:
            return StepResult(replace(case, read_failures=failures), (ReadLabel(case.photo_ids),))
        return handoff(replace(case, read_failures=failures), "unreadable_label", {"photos": str(len(case.photo_ids))})
    return _reprompt(case, now, policy)


def _readback(question: Question, value: str) -> Say:
    shown = value.rstrip().removesuffix(".")  # "I understood: {value}." adds its own full stop
    if question.kind == Kind.DATE:
        with suppress(ValueError):  # a value that is not an ISO date is shown as she gave it
            shown = date.fromisoformat(value).strftime("%d/%m/%Y")
    elif question.field in READBACK_UNITS:
        shown = READBACK_UNITS[question.field].format(_indian_grouping(shown))
    return Say("readback", MappingProxyType({"value": shown}), readback_buttons(question.id, value))


def _waiting_readback(case: Case, question: Question, value: str) -> Say:
    """The read-back still waiting for her yes, again: her label's own FSSAI number is offered as her label shows
    it (planner.printed_answer), any other answer as she gave it."""
    return printed_say(value) if value == printed_answer(case, question) else _readback(question, value)


def _indian_grouping(number: str) -> str:
    """12345678.5 as 1,23,45,678.5, as prices are written in India, so she can check it at a glance. Anything that
    is not a plain number stays as it is."""
    whole, dot, fraction = number.partition(".")
    if len(whole) <= 3 or not (whole.isascii() and whole.isdigit()):
        return number
    head, tail = whole[:-3], whole[-3:]
    pairs = [head[max(0, end - 2):end] for end in range(len(head), 0, -2)]
    return ",".join([*reversed(pairs), tail]) + dot + fraction


def _choice_value(case: Case, question: Question, choice: Choice, now: datetime, policy: Policy) -> tuple[str, Source]:
    if question.id == "q_batch" and choice.value == "new":
        code = BATCH_CODES.get(case.fact("category") or "", "AN")
        made = india_time(now)  # the day and minute she started it, in India: two lots of one day keep apart
        return f"{code}-{made:%y%m%d}-{made:%H%M}", Source.ANGATLO
    if question.id == "q_storage" and choice.value == "yes":
        return policy.default_storage, Source.ANGATLO
    if question.id == "q_allergens" and choice.value == "yes":
        return contains_line(allergen_groups(case)), Source.ANGATLO
    return choice.value, Source.MAKER


def _chose(case: Case, question: Question, choice: Choice, now: datetime, policy: Policy) -> StepResult:
    if choice.handoff:
        return handoff(case, choice.handoff, {"question": question.id})
    if choice.follow_up:
        return ask(case, choice.follow_up, policy)
    value, source = _choice_value(case, question, choice, now, policy)
    moved = advance(with_fact(case, question.field, value, source), policy)
    if question.id == "q_batch" and choice.value == "new":  # she keeps the number for her own records
        return StepResult(moved.case, (_say("batch_made", batch=value), *moved.commands))
    return moved


def _answered(case: Case, question: Question, value: str, now: datetime, policy: Policy) -> StepResult:
    if question.field == "fssai_number" and value == NO_FSSAI:  # she has none: what to apply for, and a helper
        return handoff(with_fact(case, "fssai_verified", "no", Source.MAKER), "register_fssai", {"number": ""},
                       (_say("register_fssai_steps"),))
    choice = question.choice(value)
    if choice is not None:  # a spoken or typed choice ("new", "none") counts the same as its button
        return _chose(case, question, choice, now, policy)
    if question.kind == Kind.CHOICE:
        return _misread(case, question, policy)
    if question.readback:
        return StepResult(replace(case, proposed=value), (_readback(question, value),))
    return advance(with_fact(case, question.field, value, Source.MAKER), policy)


def _misread(case: Case, question: Question, policy: Policy) -> StepResult:
    misreads = case.misreads + 1
    if misreads >= policy.max_misreads:
        return handoff(replace(case, misreads=misreads), "couldnt_understand", {"question": question.id})
    # The prompt she did not answer, again: "Is that correct?" while her answer waits for her yes (as resend does).
    again = (question_say(case, question, policy) if case.proposed is None
             else _waiting_readback(case, question, case.proposed))
    return StepResult(replace(case, misreads=misreads), (_say("not_understood"), again))


def _readback_reply(case: Case, event: Event) -> bool | None:
    """Her reply to "Is that correct?": True for Correct, False for Change, None for anything else. A plain yes or
    no, typed or spoken, counts as its button, and comes before her words are read as an answer: a "yes" to her
    food name's read-back would otherwise become her food name (live run, 4 Dec). A button of another read-back
    than the one waiting is neither; a button with no tag was sent before buttons had one (5 Dec)."""
    if isinstance(event, ButtonIn) and event.button_id.startswith("RB:"):
        said, _, tag = event.button_id.removeprefix("RB:").partition(":")
        if said not in ("yes", "no") or (tag and tag != readback_tag(case.pending, case.proposed)):
            return None
        return said == "yes"
    if isinstance(event, TextIn) and case.proposed is not None:
        return event.confirms
    return None


def _redo_dates(case: Case, problem: Say, policy: Policy) -> StepResult:
    """Her packing date and shelf life cannot be right together: both are asked again, after saying why. The dates
    printed on her old pack are dropped too: one of them beside her new answer could pass for both."""
    unprinted = replace(case.reading or LabelReading(), mfg_or_pack_date="", use_by_or_expiry="")
    planned = advance(replace(without_facts(case, DATE_FACTS), reading=unprinted), policy)
    return StepResult(planned.case, (problem, *planned.commands))


def _asking(case: Case, event: Event, now: datetime, policy: Policy) -> StepResult:
    question = QUESTIONS[case.pending] if case.pending else None
    if question is None:
        return advance(case, policy)
    reply = _readback_reply(case, event)
    if reply and case.proposed is not None:  # her yes answers the read-back, so nothing waits for one any more
        confirmed = with_fact(replace(case, proposed=None), question.field, case.proposed, Source.MAKER)
        problem = dates_problem(confirmed, india_date(now)) if question.field in DATE_FACTS else None
        return _redo_dates(confirmed, problem, policy) if problem else advance(confirmed, policy)
    if reply is False:  # never the answer she just said no to, even when her label shows it
        return ask(case, question.id, policy, offer_printed=False)
    if isinstance(event, ButtonIn) and event.button_id.startswith(f"A:{question.id}:"):
        choice = question.choice(event.button_id.split(":", 2)[2])
        return _chose(case, question, choice, now, policy) if choice else resend(case, policy)
    if isinstance(event, TextIn) and event.answer is not None:
        return _answered(case, question, event.answer, now, policy)
    if isinstance(event, TextIn):
        return _misread(case, question, policy)
    return _reprompt(case, now, policy)


def _rendering(case: Case, event: Event, now: datetime, policy: Policy) -> StepResult:
    if isinstance(event, Rendered) and event.label_hash == case.label_hash:
        ready = replace(case, label_png=event.png_id, label_pdf=event.pdf_id)
        review = label_review(ready)
        return StepResult(review.case, (SendLabel(event.png_id, event.pdf_id), *review.commands))
    if isinstance(event, RenderFailed):
        return handoff(case, "render_failed", {"reason": event.reason})
    return _reprompt(case, now, policy)


def _label_review(case: Case, event: Event, now: datetime, policy: Policy) -> StepResult:
    expected = f"G1:{short(case.label_hash or '')}"
    if isinstance(event, LabelNotSent):  # she has not seen her label: a helper sends it, then she can approve
        return handoff(replace(case, label_png=None, label_pdf=None), "label_delivery", {"reason": event.reason})
    if isinstance(event, ButtonIn) and event.button_id == expected:
        problem = dates_problem(case, india_date(now), as_printed=True)  # what her new label prints, today
        if problem:
            return _redo_dates(case, problem, policy)
        planned = advance(replace(case, approvals=case.approvals | {expected}), policy)
        batch = batch_of(case)  # the label she approved is the one this batch is packed under: keep it in her log
        return StepResult(planned.case, (batch, *planned.commands) if batch else planned.commands)
    if isinstance(event, ButtonIn) and event.button_id == "CHANGE:label":
        return handoff(case, "label_change", {"label_hash": case.label_hash or ""})
    return _reprompt(case, now, policy)


def _price_review(case: Case, event: Event, now: datetime, policy: Policy) -> StepResult:
    expected = f"G2:{price_key(case)}"
    if isinstance(event, ButtonIn) and event.button_id == expected:
        return advance(replace(case, approvals=case.approvals | {expected}), policy)
    if isinstance(event, ButtonIn) and event.button_id == "CHANGE:price":
        return ask(without_facts(case, ("selling_price",)), "q_selling_price", policy)
    return _reprompt(case, now, policy)


def _listing_errors(case: Case, errors: tuple[str, ...], policy: Policy) -> StepResult:
    names = tuple(name for marker, facts in LISTING_ERROR_FACTS if any(marker in e for e in errors)
                  for name in facts if case.fact(name) is not None)
    if not names:
        return handoff(case, "listing_error", {"errors": "; ".join(errors)})
    cleared = without_facts(case, names)
    if "fssai_verified" in names:
        cleared = replace(cleared, done_handoffs=cleared.done_handoffs - {VERIFY_FSSAI})
    planned = advance(cleared, policy)
    problem = names[0].replace("_", " ")
    return StepResult(planned.case, (_say("listing_needs_fix", problem=problem), *planned.commands))


def _validating(case: Case, event: Event, now: datetime, policy: Policy) -> StepResult:
    if isinstance(event, Validated) and not event.errors:
        return advance(replace(case, validated_key=submit_key(case), validator_retries=0), policy)
    if isinstance(event, Validated):
        return _listing_errors(case, event.errors, policy)
    if isinstance(event, ValidatorDown):
        retries = case.validator_retries + 1
        if retries > policy.max_validator_retries:
            return handoff(case, "listing_error", {"errors": event.reason or "validator unavailable"})
        return StepResult(replace(case, validator_retries=retries),
                          (StartTimer(VALIDATE_RETRY, policy.validator_retry_seconds), _say("validator_down")))
    if isinstance(event, TimerFired) and event.name == VALIDATE_RETRY:
        return StepResult(case, (ValidateListing(MappingProxyType(listing_facts(case))),))
    return _reprompt(case, now, policy)


def _submit_review(case: Case, event: Event, now: datetime, policy: Policy) -> StepResult:
    key = submit_key(case)
    if isinstance(event, ButtonIn) and event.button_id == f"G3:{short(key)}":
        approved = replace(case, approvals=case.approvals | {event.button_id}, stage=Stage.SUBMITTING)
        return StepResult(approved, (SubmitListing(key, MappingProxyType(listing_facts(case))), _say("submitting")))
    if isinstance(event, ButtonIn) and event.button_id == "LATER":
        return StepResult(case, (_say("later_ok"),))
    return _reprompt(case, now, policy)


def _submitting(case: Case, event: Event, now: datetime, policy: Policy) -> StepResult:
    if isinstance(event, Submitted):  # then until when her batch may be sold, by her and online
        done = replace(case, submission_ref=event.reference, stage=Stage.SUBMITTED)
        return StepResult(done, (_say("submitted", reference=event.reference), *freshness_say(done)))
    if isinstance(event, SubmitFailed):
        return handoff(case, "listing_error", {"errors": event.reason})
    return _reprompt(case, now, policy)


def _resend_only(case: Case, event: Event, now: datetime, policy: Policy) -> StepResult:
    return _reprompt(case, now, policy)


HANDLERS: MappingProxyType[Stage, Handler] = MappingProxyType({
    Stage.NEW: _new, Stage.CONSENT: _consent, Stage.PHOTOS: _photos, Stage.READING: _reading,
    Stage.ASKING: _asking, Stage.WAITING: _resend_only, Stage.RENDERING: _rendering,
    Stage.LABEL_REVIEW: _label_review, Stage.PRICE_REVIEW: _price_review, Stage.VALIDATING: _validating,
    Stage.SUBMIT_REVIEW: _submit_review, Stage.SUBMITTING: _submitting, Stage.SUBMITTED: _resend_only,
    Stage.CLOSED: _new,
})


def step(case: Case, event: Event, now: datetime, policy: Policy = DEFAULT_POLICY) -> StepResult:
    """Apply one event to the case and return the new case plus the commands to carry out."""
    early = _global(case, event, policy)
    if early is not None:
        return early
    return HANDLERS[case.stage](case, event, now, policy)
