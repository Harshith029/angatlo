"""Sorts label gaps by who can fix them: Angatlo, the maker, a lab or a café helper."""
from collections.abc import Iterable
from dataclasses import dataclass

from angatlo.models import Finding, FixKind
from angatlo.rules.items import ITEMS_BY_KEY

RETAKE_ACTION = "Send a clearer photo of this part of the label."


@dataclass(frozen=True)
class Fix:
    key: str
    label: str
    rule: str
    note: str
    action: str


@dataclass(frozen=True)
class FixPlan:
    drafts: tuple[Fix, ...] = ()  # Angatlo writes it; she confirms
    her_facts: tuple[Fix, ...] = ()  # only she knows it
    lab: tuple[Fix, ...] = ()  # needs a lab report or her own trial
    helper: tuple[Fix, ...] = ()  # a café helper checks the papers
    retake: tuple[Fix, ...] = ()  # the photo was unreadable

    @property
    def all_fixes(self) -> tuple[Fix, ...]:
        return self.retake + self.drafts + self.her_facts + self.lab + self.helper

    @property
    def is_empty(self) -> bool:
        return not self.all_fixes

    @property
    def needs_retake(self) -> bool:
        return bool(self.retake)


def _to_fix(finding: Finding) -> Fix:
    action = RETAKE_ACTION if finding.retake else ITEMS_BY_KEY[finding.key].action
    return Fix(key=finding.key, label=finding.label, rule=finding.rule, note=finding.note, action=action)


def sort_fixes(findings: Iterable[Finding]) -> FixPlan:
    """Group every gap by who fixes it. Present and not-needed items are left out."""
    gaps = [f for f in findings if f.is_gap]

    def group(kind: FixKind) -> tuple[Fix, ...]:
        return tuple(_to_fix(f) for f in gaps if not f.retake and f.fix_kind == kind)

    return FixPlan(
        drafts=group(FixKind.DRAFT),
        her_facts=group(FixKind.HER_FACT),
        lab=group(FixKind.LAB),
        helper=group(FixKind.HELPER),
        retake=tuple(_to_fix(f) for f in gaps if f.retake),
    )
