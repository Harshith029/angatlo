"""The cost report (cli/cost_report.py): what each case cost and how long hers took, from the bot's database."""
from datetime import timedelta

import pytest
from test_costs import USAGE
from test_sqlite_store import T0, ticking

from angatlo.cli import cost_report
from angatlo.runtime.sqlite_store import Database, SqliteAudit, SqliteMeter, SqliteSpend

NOW = T0 + timedelta(days=1, hours=2)  # 4 Dec, 11:30 in India
KEPT = "| c1 | 3 Dec, 09:30 | 4 | 3 | 4,000 | 3,000 | 20 min | 42 min 30 s | Rs 25.75 |"
DELETED = "| c2 | 4 Dec, 09:30 | 0 | 2 | 0 | 0 | deleted | deleted | Rs 0.50 |"


@pytest.fixture
def path(tmp_path):
    """A database with two cases: c1 still kept, with its steps; c2 deleted, so only what it used is left."""
    where = tmp_path / "angatlo.db"
    database = Database(where)
    try:
        audit = SqliteAudit(database, clock=ticking(T0, T0 + timedelta(minutes=20),
                                                    T0 + timedelta(minutes=42, seconds=30)))
        audit.record("c1", "event", "TextIn")
        audit.record("c1", "say", "label_ready")
        audit.record("c1", "say", "listing_passes")
        meter = SqliteMeter(database, clock=ticking(*[T0] * 4, T0 + timedelta(days=1), T0 + timedelta(days=1)))
        for (service, unit), quantity in USAGE.items():
            meter.record("c1", service, unit, quantity)
        meter.record("c2", "sarvam_stt", "calls", 1)
        meter.record("c2", "sarvam_stt", "calls", 1)
        spend = SqliteSpend(database, clock=ticking(T0 - timedelta(hours=1), T0, T0 + timedelta(hours=1)))
        spend.charge("sarvam_stt", 25)  # before the first case: not in the cross-check
        spend.charge("sarvam_doc_ai", 800)
        spend.charge("sarvam_tts", 41)
    finally:
        database.close()
    return where


def report(path, *options: str) -> str:
    out = path.parent / "cost-report.md"
    assert cost_report.main(["--db", str(path), "--out", str(out), *options], now=lambda: NOW) == 0
    return out.read_text(encoding="utf-8")


def test_each_case_is_priced_with_how_long_her_label_and_listing_took(path):
    written = report(path)
    assert KEPT in written and DELETED in written
    assert written.index(KEPT) < written.index(DELETED)  # in the order the cases began
    assert "Made on 4 Dec 2026, 11:30 India time" in written


def test_the_summary_gives_the_middle_the_average_and_the_highest_case(path):
    written = report(path)
    assert "- Cases: 2" in written
    assert "median Rs 13.13, mean Rs 13.13, highest Rs 25.75" in written  # (25.75 + 0.50) / 2, rounded up


def test_each_cost_is_called_an_upper_estimate_of_what_sarvam_charged(path):
    """CodeRabbit, 5 Dec: "each cost is at most what Sarvam charged" said the reverse of what the figures are."""
    written = report(path)
    assert "Each cost is an upper estimate of what Sarvam charged:" in written
    assert "at most what Sarvam charged" not in written


def test_the_spend_guards_ledger_is_shown_beside_from_the_first_case_on(path):
    assert "The spend guard charged Rs 8.41 from 3 Dec, 09:30 to now" in report(path)


def test_since_counts_only_the_cases_that_began_on_or_after_that_india_date(path):
    written = report(path, "--since", "2026-12-04")
    assert DELETED in written and KEPT not in written
    assert "- Cases: 1" in written and "from 4 Dec 2026" in written


def test_a_service_with_no_price_is_named_in_the_summary(path):
    database = Database(path)
    try:
        SqliteMeter(database, clock=lambda: T0).record("c1", "gemini", "tokens", 900)
    finally:
        database.close()
    assert "Used, but not priced here: gemini (tokens), in 1 case." in report(path)


def test_an_empty_database_says_no_case_has_used_a_paid_service(tmp_path):
    Database(tmp_path / "angatlo.db").close()
    assert "No case has used a paid service yet." in report(tmp_path / "angatlo.db")


def test_without_out_the_report_is_printed(path, capsys):
    assert cost_report.main(["--db", str(path)], now=lambda: NOW) == 0
    assert KEPT in capsys.readouterr().out


def test_a_missing_database_is_reported_and_none_is_made(tmp_path, capsys):
    missing = tmp_path / "none.db"
    assert cost_report.main(["--db", str(missing)], now=lambda: NOW) == 1
    assert "No database at" in capsys.readouterr().err and not missing.exists()
