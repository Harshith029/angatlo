"""The web chat's store and Messenger port (adapters/webchat.py): her chat in order, both sides; her files
for her alone; a resent message written once; caps that hold; and a delete that leaves only the goodbye."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from angatlo.adapters.webchat import ANGATLO, FILE, HELPER, HER, MEDIA_ID, TAP, TEXT, UploadRefused, WebChat
from angatlo.agent.state import Case
from angatlo.runtime.ports import WEB_MAKER, Media, OutgoingButton, PermanentError
from angatlo.runtime.sqlite_store import Database, SqliteCaseStore

SAVITRI = f"{WEB_MAKER}0123456789abcdef01234567"
LAKSHMI = f"{WEB_MAKER}89abcdef0123456701234567"
PHOTO = Media("", "image/jpeg", b"\xff\xd8\xff\xe0 a label photo")
VOICE = Media("", "audio/webm", b"\x1aE\xdf\xa3 a voice note")


@pytest.fixture
def database(tmp_path):
    opened = Database(tmp_path / "angatlo.db")
    yield opened
    opened.close()


def test_her_chat_holds_both_sides_in_the_order_they_were_written(database):
    chat = WebChat(database)
    assert chat.add_line(SAVITRI, "web-1", TEXT, "hi").new
    chat.send_buttons(SAVITRI, "Shall we start?", [OutgoingButton("G0:yes", "Yes"), OutgoingButton("G0:no", "No")])
    assert chat.add_line(SAVITRI, "web-2", TAP, "Yes").new
    chat.send_text(SAVITRI, "Send a photo of your label.")
    read = chat.lines(SAVITRI)
    assert [(line.side, line.kind, line.text) for line in read.lines] == [
        (HER, TEXT, "hi"), (ANGATLO, "buttons", "Shall we start?"), (HER, TAP, "Yes"),
        (ANGATLO, TEXT, "Send a photo of your label.")]
    assert read.lines[1].buttons == (OutgoingButton("G0:yes", "Yes"), OutgoingButton("G0:no", "No"))
    assert read.first == read.lines[0].id and not read.more
    assert chat.lines(SAVITRI, after=read.lines[1].id).lines == read.lines[2:]


def test_a_helpers_words_land_in_her_chat_as_the_helpers(database):
    """The helper console's "Write to her": a web maker has no number for a helper to call."""
    chat = WebChat(database)
    chat.send_text(SAVITRI, "A helper is checking your FSSAI number.")
    chat.send_from_helper(SAVITRI, "Namaste! I am checking it now.")
    assert [(line.side, line.kind, line.text) for line in chat.lines(SAVITRI).lines] == [
        (ANGATLO, TEXT, "A helper is checking your FSSAI number."), (HELPER, TEXT, "Namaste! I am checking it now.")]
    with pytest.raises(PermanentError):
        chat.send_from_helper(SAVITRI, "")
    with pytest.raises(PermanentError):
        chat.send_from_helper("919800000001", "Namaste!")  # a WhatsApp maker: this channel cannot reach her
    assert len(chat.lines(SAVITRI).lines) == 2


def test_her_last_lines_come_oldest_first(database):
    """What the helper console shows on her task."""
    chat = WebChat(database)
    for number in range(5):
        chat.send_text(SAVITRI, f"line {number}")
    chat.send_text(LAKSHMI, "another chat")
    assert [line.text for line in chat.last_lines(SAVITRI, 3)] == ["line 2", "line 3", "line 4"]
    assert chat.last_lines(f"{WEB_MAKER}ffffffffffffffffffffffff", 3) == ()


def test_a_long_chat_is_read_a_page_at_a_time(database):
    chat = WebChat(database)
    for number in range(5):
        chat.send_text(SAVITRI, f"line {number}")
    first = chat.lines(SAVITRI, limit=3)
    assert [line.text for line in first.lines] == ["line 0", "line 1", "line 2"] and first.more
    rest = chat.lines(SAVITRI, after=first.lines[-1].id, limit=3)
    assert [line.text for line in rest.lines] == ["line 3", "line 4"] and not rest.more
    assert rest.first == first.first
    assert chat.lines(SAVITRI, after=rest.lines[-1].id) == type(rest)(first.first, (), more=False)  # none after


def test_a_page_and_her_chats_first_line_are_read_at_one_moment(database, monkeypatch):
    """CodeRabbit, 5 Dec: read one after the other, a page of her deleted chat could come with her new chat's first
    line; a page that knew no first line yet then showed the deleted lines, and kept them."""
    chat, cases = WebChat(database), SqliteCaseStore(database)
    cases.save(Case("c1", SAVITRI), 0)
    chat.send_text(SAVITRI, "Send a photo of your label.")
    read, replaced = database.rows, []

    def replaced_after_the_first_read(sql, parameters=()):
        found = read(sql, parameters)
        if not replaced:
            replaced.append(True)
            cases.purge(SAVITRI)  # she deletes her case, and the goodbye starts a new chat
            chat.send_text(SAVITRI, "Your data is deleted. Goodbye.")
        return found

    monkeypatch.setattr(database, "rows", replaced_after_the_first_read)
    page = chat.lines(SAVITRI)
    assert page.first == page.lines[0].id  # the page and its first line belong to one chat


def test_a_message_sent_again_is_written_once(database):
    """The page sends a message again, with the same id, when the connection dropped before the answer. The
    line already there comes back, so the routes can admit it again: the bot's inbox drops a repeat. Only its
    time moves on, to when she sent it again, so the idle clean-up counts it as new (CodeRabbit on #9)."""
    now = [datetime(2026, 12, 6, 6, 0, tzinfo=UTC)]
    chat = WebChat(database, clock=lambda: now[0])
    first = chat.add_line(SAVITRI, "web-1", TEXT, "hi")
    now[0] += timedelta(hours=1)
    again = chat.add_line(SAVITRI, "web-1", TEXT, "hi")
    assert first.new and not again.new
    assert again.line == replace(first.line, written_at=now[0].isoformat())
    assert again.line == chat.lines(SAVITRI).lines[0]  # what add_line gives is what the page reads
    assert not chat.add_line(SAVITRI, "web-1", FILE, upload=PHOTO).new  # and no second file is kept
    assert [line.text for line in chat.lines(SAVITRI).lines] == ["hi"]
    assert chat.uploads(SAVITRI) == 0


def test_a_file_sent_again_brings_back_the_file_kept_the_first_time(database):
    chat = WebChat(database)
    first = chat.add_line(SAVITRI, "web-1", FILE, upload=PHOTO).line
    assert first.media_id and first.mime_type == "image/jpeg" and first == chat.lines(SAVITRI).lines[0]
    assert chat.add_line(SAVITRI, "web-1", FILE, upload=PHOTO).line.media_id == first.media_id


def test_her_tap_keeps_the_button_she_tapped_and_brings_it_back_when_sent_again(database):
    """CodeRabbit's re-check of a522eed: the bot must be given what her chat shows, and a tap's line shows only the
    button's title, so the line keeps the button too. Only a tap keeps one."""
    chat, yes = WebChat(database), OutgoingButton("G0:yes", "Yes")
    first = chat.add_line(SAVITRI, "web-1", TAP, "Yes", tapped=yes).line
    assert first.buttons == (yes,) and first == chat.lines(SAVITRI).lines[0]
    again = chat.add_line(SAVITRI, "web-1", TAP, "No", tapped=OutgoingButton("G0:no", "No")).line
    assert replace(again, written_at=first.written_at) == first  # her first tap comes back; only its time moved on
    for kind, upload in ((TEXT, None), (FILE, PHOTO)):
        with pytest.raises(ValueError):
            chat.add_line(SAVITRI, "web-2", kind, upload=upload, tapped=yes)
    assert chat.lines(SAVITRI).lines == (again,)


def test_a_chat_has_started_once_it_has_any_line(database):
    chat = WebChat(database)
    assert not chat.started(SAVITRI)
    chat.add_line(SAVITRI, "web-1", TEXT, "hi")
    assert chat.started(SAVITRI) and not chat.started(LAKSHMI)
    chat.take_back(SAVITRI, "web-1")
    assert not chat.started(SAVITRI)
    chat.send_text(LAKSHMI, "Namaste")
    assert chat.started(LAKSHMI)


def test_a_message_the_bot_could_not_take_comes_back_out_with_its_file(database):
    """A 503 or 429: her line leaves her chat, so the page can offer "Not sent. Tap to try again"."""
    chat = WebChat(database)
    assert chat.add_line(SAVITRI, "web-1", FILE, upload=PHOTO).new
    [line] = chat.lines(SAVITRI).lines
    chat.take_back(SAVITRI, "web-1")
    assert chat.lines(SAVITRI).lines == () and chat.media(SAVITRI, line.media_id) is None
    assert chat.add_line(SAVITRI, "web-1", FILE, upload=PHOTO).new  # sent again, it is written again


def test_each_maker_sees_only_her_own_chat_and_files(database):
    chat = WebChat(database)
    chat.add_line(SAVITRI, "web-1", FILE, upload=PHOTO)
    [line] = chat.lines(SAVITRI).lines
    assert chat.media(SAVITRI, line.media_id) == Media(line.media_id, "image/jpeg", PHOTO.data)
    assert chat.media(LAKSHMI, line.media_id) is None
    assert chat.lines(LAKSHMI).lines == () and chat.lines(LAKSHMI).first is None
    chat.take_back(LAKSHMI, "web-1")  # her own message id, taken back by someone else: nothing happens
    assert len(chat.lines(SAVITRI).lines) == 1


def test_the_bot_reads_her_files_and_keeps_the_ones_it_sends(database):
    """fetch_media serves the photo check, the label reader and speech to text; send_media keeps the voice
    replies, her label's picture and its print sheet for her page."""
    chat = WebChat(database)
    chat.add_line(SAVITRI, "web-1", FILE, upload=VOICE)
    [voice] = chat.lines(SAVITRI).lines
    assert (voice.side, voice.kind, voice.mime_type) == (HER, FILE, "audio/webm")
    assert chat.fetch_media(voice.media_id) == Media(voice.media_id, "audio/webm", VOICE.data)
    chat.send_media(SAVITRI, Media("label-7", "image/png", b"\x89PNG the label"), caption="Your new label")
    label = chat.lines(SAVITRI).lines[-1]
    assert (label.side, label.kind, label.mime_type, label.text) == (ANGATLO, FILE, "image/png", "Your new label")
    assert chat.media(SAVITRI, label.media_id).data == b"\x89PNG the label"
    with pytest.raises(PermanentError):
        chat.fetch_media("no-such-file")


def test_every_file_gets_an_id_no_one_can_guess(database):
    chat = WebChat(database)
    for number in range(20):
        chat.add_line(SAVITRI, f"web-{number}", FILE, upload=PHOTO)
    ids = {line.media_id for line in chat.lines(SAVITRI).lines}
    assert len(ids) == 20 and all(MEDIA_ID.fullmatch(media_id) for media_id in ids)


def test_the_web_chat_reaches_web_makers_only(database):
    chat = WebChat(database)
    assert chat.reaches(SAVITRI)
    assert not chat.reaches("919800000001") and not chat.reaches("IN.13491208655302741918")
    with pytest.raises(PermanentError):
        chat.send_text("919800000001", "Namaste")
    assert chat.lines("919800000001").lines == ()


@pytest.mark.parametrize("send", [
    lambda chat: chat.send_text(SAVITRI, ""),
    lambda chat: chat.send_buttons(SAVITRI, "Shall we start?", []),
    lambda chat: chat.send_media(SAVITRI, Media("only-an-id", "image/png")),
])
def test_an_empty_message_is_refused_before_anything_is_written(database, send):
    chat = WebChat(database)
    with pytest.raises(PermanentError):
        send(chat)
    assert chat.lines(SAVITRI).lines == ()


def test_her_uploads_stop_at_her_cap(database):
    chat = WebChat(database, uploads_per_maker=2)
    assert chat.add_line(SAVITRI, "web-1", FILE, upload=PHOTO).new
    assert chat.add_line(SAVITRI, "web-2", FILE, upload=VOICE).new
    with pytest.raises(UploadRefused) as refused:
        chat.add_line(SAVITRI, "web-3", FILE, upload=PHOTO)
    assert refused.value.why == "her_uploads"
    assert chat.add_line(SAVITRI, "web-3", TEXT, "my label is ready").new  # she can still type
    assert chat.add_line(LAKSHMI, "web-1", FILE, upload=PHOTO).new  # and the cap is hers alone
    assert chat.uploads(SAVITRI) == 2


def test_uploads_stop_when_the_web_files_fill_their_space_but_the_bots_replies_never_do(database):
    chat = WebChat(database, total_bytes=len(PHOTO.data) + 10)
    assert chat.add_line(SAVITRI, "web-1", FILE, upload=PHOTO).new
    with pytest.raises(UploadRefused) as refused:
        chat.add_line(LAKSHMI, "web-1", FILE, upload=PHOTO)
    assert refused.value.why == "all_uploads"
    assert chat.lines(LAKSHMI).lines == ()  # her line was not written either
    chat.send_media(SAVITRI, Media("voice-1", "audio/mpeg", b"ID3 a voice reply"))  # past the space: still sent
    assert chat.stored_bytes() == len(PHOTO.data) + len(b"ID3 a voice reply")


def test_deleting_her_case_leaves_her_chat_with_only_the_goodbye(database):
    """The core sends its goodbye after the delete. Her chat then begins at a new line, never one used
    before, which tells the page to clear what it showed."""
    chat, cases = WebChat(database), SqliteCaseStore(database)
    chat.send_text(LAKSHMI, "Namaste")  # another maker's chat, written before hers
    cases.save(Case("c1", SAVITRI), 0)
    chat.add_line(SAVITRI, "web-1", FILE, upload=PHOTO)
    chat.send_media(SAVITRI, Media("label-7", "application/pdf", b"%PDF the sheet"))
    before = chat.lines(SAVITRI)
    cases.purge(SAVITRI)
    chat.send_text(SAVITRI, "Your data is deleted. Goodbye.")
    after = chat.lines(SAVITRI)
    assert [line.text for line in after.lines] == ["Your data is deleted. Goodbye."]
    assert after.first > before.lines[-1].id
    assert all(chat.media(SAVITRI, line.media_id) is None for line in before.lines)
    assert chat.uploads(SAVITRI) == 0 and chat.stored_bytes() == 0
    assert [line.text for line in chat.lines(LAKSHMI).lines] == ["Namaste"]
