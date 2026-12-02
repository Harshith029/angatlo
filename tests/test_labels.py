"""Her drawn label: drawn once per content, kept with her case, and sent to her as real files."""
import pytest
from test_label_template import HASH, PRODUCT, READING
from test_runtime import MAKER, NOW, finish_demo, make_world, run_demo
from test_sqlite_store import sqlite_runtime

from angatlo.agent.state import Case
from angatlo.runtime.labels import LabelMaker
from angatlo.runtime.ports import PermanentError, TemporaryError
from angatlo.runtime.sqlite_store import Database, SqliteCaseStore, SqliteLabels

PNG = b"\x89PNG\r\n\x1a\n" + b"label"
PDF = b"%PDF-1.7\n" + b"sheet"


class CountingDrawer:
    """Stands in for Edge: counts what it is asked to draw, and can be made to fail."""

    def __init__(self) -> None:
        self.pages: list[tuple[str, str]] = []
        self.fail_with: Exception | None = None

    def draw(self, label_page: str, sheet_page: str) -> tuple[bytes, bytes]:
        if self.fail_with is not None:
            raise self.fail_with
        self.pages.append((label_page, sheet_page))
        return PNG, PDF


class Logo:
    def __init__(self) -> None:
        self.bundled = False

    def __call__(self) -> bool:
        return self.bundled


@pytest.fixture
def database(tmp_path):
    opened = Database(tmp_path / "angatlo.db")
    yield opened
    opened.close()


@pytest.fixture
def drawer():
    return CountingDrawer()


@pytest.fixture
def logo():
    return Logo()


@pytest.fixture
def maker(database, drawer, logo):
    SqliteCaseStore(database).save(Case("case-1", MAKER), 0)  # a label is kept only while she has a case
    return LabelMaker(drawer, SqliteLabels(database, clock=lambda: NOW), has_logo=logo)


def test_her_label_is_drawn_once_kept_and_loaded_back_to_send(maker, drawer):
    png, pdf = maker.render(MAKER, READING, PRODUCT, HASH)
    assert (png.media_id, png.mime_type, pdf.media_id, pdf.mime_type) == (
        f"label-{HASH}.png", "image/png", f"label-{HASH}.pdf", "application/pdf")
    assert maker.render(MAKER, READING, PRODUCT, HASH) == (png, pdf)
    assert len(drawer.pages) == 1  # the second time it came from what was kept
    assert maker.load(MAKER, png.media_id).data == PNG
    assert maker.load(MAKER, pdf.media_id).data == PDF
    label_page, sheet_page = drawer.pages[0]
    assert "Sambar Podi" in label_page and sheet_page.count('<section class="label') == 4


def test_a_draft_label_is_drawn_again_once_the_official_logo_is_bundled(maker, drawer, logo):
    maker.render(MAKER, READING, PRODUCT, HASH)
    assert "not ready to print" in drawer.pages[0][0]
    logo.bundled = True
    maker.render(MAKER, READING, PRODUCT, HASH)
    assert len(drawer.pages) == 2 and "not ready to print" not in drawer.pages[1][0]
    maker.render(MAKER, READING, PRODUCT, HASH)
    assert len(drawer.pages) == 2


def test_a_label_for_a_maker_whose_case_is_gone_is_not_kept(maker, database):
    SqliteCaseStore(database).purge(MAKER)
    with pytest.raises(PermanentError, match="no longer here"):
        maker.render(MAKER, READING, PRODUCT, HASH)
    assert SqliteLabels(database).get(MAKER, HASH) is None


def test_deleting_her_case_deletes_her_labels_and_no_one_elses(maker, database):
    SqliteCaseStore(database).save(Case("case-2", "919800000002"), 0)
    maker.render(MAKER, READING, PRODUCT, HASH)
    maker.render("919800000002", READING, PRODUCT, HASH)
    SqliteCaseStore(database).purge(MAKER)
    assert SqliteLabels(database).get(MAKER, HASH) is None
    assert SqliteLabels(database).get("919800000002", HASH) is not None


@pytest.mark.parametrize("media_id", [f"label-{HASH}.gif", "label-xyz.png", f"label-{'0' * 64}.png", "photo.png"])
def test_only_a_label_kept_for_her_can_be_loaded(maker, media_id):
    maker.render(MAKER, READING, PRODUCT, HASH)
    with pytest.raises(PermanentError, match="no such label"):
        maker.load(MAKER, media_id)
    with pytest.raises(PermanentError, match="no such label"):
        maker.load("919800000002", f"label-{HASH}.png")  # never another maker's


def test_kept_labels_are_drawn_again_when_the_label_design_changes(database, drawer, logo):
    """Review, 1 Dec: a label kept before a design or size fix was sent unchanged."""
    SqliteCaseStore(database).save(Case("case-1", MAKER), 0)
    labels = SqliteLabels(database, clock=lambda: NOW)
    LabelMaker(drawer, labels, has_logo=logo, version=1).render(MAKER, READING, PRODUCT, HASH)
    LabelMaker(drawer, labels, has_logo=logo, version=1).render(MAKER, READING, PRODUCT, HASH)
    LabelMaker(drawer, labels, has_logo=logo, version=2).render(MAKER, READING, PRODUCT, HASH)
    assert len(drawer.pages) == 2


def test_only_her_latest_three_labels_are_kept(maker, database):
    """Review, 1 Dec: every correction kept another picture and PDF until her case was deleted."""
    hashes = [f"{n:064x}" for n in range(1, 6)]
    for label_hash in hashes:
        maker.render(MAKER, READING, PRODUCT, label_hash)
    labels = SqliteLabels(database)
    assert [labels.get(MAKER, label_hash) is not None for label_hash in hashes] == [False, False, True, True, True]


def test_a_drawing_failure_reaches_the_core_as_the_ports_error_and_keeps_nothing(maker, drawer, database):
    drawer.fail_with = TemporaryError("Edge timed out")
    with pytest.raises(TemporaryError):
        maker.render(MAKER, READING, PRODUCT, HASH)
    assert SqliteLabels(database).get(MAKER, HASH) is None


def test_the_demo_sends_her_the_drawn_label_as_real_files_and_her_delete_removes_it(database, drawer):
    world = make_world()
    world.renderer = LabelMaker(drawer, SqliteLabels(database, clock=lambda: NOW), has_logo=lambda: False)
    world.runtime = sqlite_runtime(world, database)
    phone = run_demo(world)
    finish_demo(world, phone)
    sent = [media for to, media in world.messenger.sent_media if to == MAKER and media.mime_type != "audio/ogg"]
    assert [(media.mime_type, media.data) for media in sent] == [("image/png", PNG), ("application/pdf", PDF)]
    label_hash = SqliteCaseStore(database).load(MAKER).label_hash
    assert SqliteLabels(database).get(MAKER, label_hash) is not None
    phone.text("please delete my data")
    phone.tap("DEL:yes")
    assert SqliteLabels(database).get(MAKER, label_hash) is None
