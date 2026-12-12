"""The web chat: the Messenger port on SQLite, for makers who chat on Angatlo's own page.

Her chat is a list of lines (web_lines), hers and Angatlo's, with the files in it (web_media): the photos
and voice notes she sent, and the voice replies, label pictures and print sheets sent to her. The chat's
routes (angatlo/webchat.py) write her lines and read her chat; the engine writes Angatlo's lines through
the Messenger port and reads her files through fetch_media, so the photo check, the label reader and
speech to text work as they do on WhatsApp.

- A web maker's id is WEB_MAKER and a hash of her cookie's secret (the routes make it). This channel
  reaches no one else, so in web mode a WhatsApp maker is sent nothing (Messenger.reaches).
- Each of her lines carries her message's id, once: a message the page sends again after a dropped
  connection is written once, and the line already there comes back to the routes, which admit it again
  (the bot's inbox drops a repeat). Its time moves on to when she sent it again, so the idle clean-up counts
  it as new. One the bot could not take comes back out, file and all (take_back).
- Line ids only grow, and are never used twice, even after a delete (AUTOINCREMENT). So her chat's first
  line is a new one after her case is deleted, which tells the page to clear what it showed.
- Her files answer to her own id alone (media). A file's id is 128 random bits.
- Caps: each maker may send 200 files and 50 MB, so a few chats cannot fill the space every maker shares,
  and uploads stop once the web chat's files fill 2 GB. The bot's own files are never refused: a reply she
  does not get would be worse.
- Deleting her case deletes her chat and her files in the same step (SqliteCaseStore.purge).
- A café helper can write in her chat too (the helper console's "Write to her"), since a web maker has no
  number to call. Her page labels those lines as the helper's.
"""
from __future__ import annotations

import json
import re
import secrets
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any, NamedTuple

from angatlo.runtime.ports import WEB_MAKER, Media, OutgoingButton, PermanentError
from angatlo.runtime.sqlite_store import Clock, Database, utc_now

SERVICE = "web chat"
HER, ANGATLO, HELPER = "her", "angatlo", "helper"  # who wrote a line
TEXT, TAP, BUTTONS, FILE = "text", "tap", "buttons", "file"  # what a line is: words, a button she tapped...
HER_KINDS = (TEXT, TAP, FILE)
UPLOADS_PER_MAKER = 200
BYTES_PER_MAKER = 50 * 1024**2  # her files together: the photos and voice notes of about ten full cases
TOTAL_BYTES = 2 * 1024**3  # every web file together; past this, uploads stop (the helper console shows it)
LINES_PER_READ = 100
MEDIA_ID = re.compile(r"[A-Za-z0-9_-]{22}")  # secrets.token_urlsafe(16)
_LINE_COLUMNS = ("SELECT line.id, line.side, line.kind, line.body, line.buttons, line.media_id, "
                 "COALESCE(file.mime_type, ''), line.written_at FROM web_lines AS line "
                 "LEFT JOIN web_media AS file ON file.media_id = line.media_id")


class UploadRefused(PermanentError):
    """Her file was not kept: she has sent her share of files or bytes ("her_uploads"), or the web files fill
    their space ("all_uploads")."""

    def __init__(self, why: str) -> None:
        super().__init__(f"{SERVICE}: upload refused ({why})")
        self.why = why


@dataclass(frozen=True)
class Line:
    id: int
    side: str  # HER, ANGATLO or HELPER
    kind: str  # TEXT, TAP, BUTTONS or FILE
    text: str = field(repr=False)  # the words; for a file, its caption
    buttons: tuple[OutgoingButton, ...] = ()  # Angatlo's choices; on her tap, the one she tapped, for the bot
    media_id: str = ""
    mime_type: str = ""
    written_at: str = ""


@dataclass(frozen=True)
class Chat:
    first: int | None  # her chat's first line, None while it is empty; a new one means it was deleted
    lines: tuple[Line, ...]
    more: bool  # more lines wait after these


class Written(NamedTuple):
    line: Line  # her line for the message, with its file's id
    new: bool  # False when her chat had it already (the page sent it again), so only its time moved on


class WebChat:
    """The Messenger port, and her chat for the routes. Safe to share between threads (one connection each)."""

    def __init__(self, database: Database, clock: Clock = utc_now, uploads_per_maker: int = UPLOADS_PER_MAKER,
                 bytes_per_maker: int = BYTES_PER_MAKER, total_bytes: int = TOTAL_BYTES) -> None:
        self._db = database
        self._clock = clock
        self._uploads_per_maker = uploads_per_maker
        self._bytes_per_maker = bytes_per_maker
        self._total_bytes = total_bytes

    # ---------- the Messenger port ----------

    def reaches(self, maker_id: str) -> bool:
        return maker_id.startswith(WEB_MAKER) and len(maker_id) > len(WEB_MAKER)

    def send_text(self, to: str, text: str) -> str:
        if not text:
            raise PermanentError(f"{SERVICE}: a message needs words")
        return self._write(to, TEXT, text)

    def send_buttons(self, to: str, body: str, buttons: Sequence[OutgoingButton]) -> str:
        if not body or not buttons:
            raise PermanentError(f"{SERVICE}: buttons need words and at least one button")
        return self._write(to, BUTTONS, body, buttons=buttons)

    def send_media(self, to: str, media: Media, caption: str = "") -> str:
        if not media.data or not media.mime_type:
            raise PermanentError(f"{SERVICE}: a file needs its bytes and its type")
        return self._write(to, FILE, caption, upload=media)

    def fetch_media(self, media_id: str) -> Media:
        found = self._db.rows("SELECT mime_type, data FROM web_media WHERE media_id = ?", (media_id,))
        if not found:
            raise PermanentError(f"{SERVICE}: no such file")
        [(mime_type, data)] = found
        return Media(media_id, mime_type, bytes(data))

    # ---------- her side, for the routes ----------

    def add_line(self, maker_id: str, message_id: str, kind: str, text: str = "",
                 upload: Media | None = None, tapped: OutgoingButton | None = None) -> Written:
        """Her line, with the file she sent if any, written together. A tap's line shows only the title, so it keeps
        the button she tapped too. When her chat has a line for this message already (the page sent it again), that
        line, with only its time moved on (_sent_again): the bot is given what it says. UploadRefused past a cap."""
        if (kind not in HER_KINDS or (kind == FILE) != (upload is not None) or (tapped is not None and kind != TAP)
                or not self.reaches(maker_id)):
            raise ValueError("her line is words, a tap (with its button) or a file, from a web chat maker")
        with self._db.transaction() as connection:
            found = connection.execute(f"{_LINE_COLUMNS} WHERE line.maker_id = ? AND line.message_id = ?",
                                       (maker_id, message_id)).fetchone()
            if found:
                return Written(self._sent_again(connection, _line(found)), new=False)
            media_id, mime_type = "", ""
            if upload is not None:
                self._check_room(connection, maker_id, len(upload.data))
                media_id, mime_type = self._keep(connection, maker_id, HER, upload), upload.mime_type
            written_at, buttons = self._now(), () if tapped is None else (tapped,)
            line_id = self._insert(connection, maker_id, HER, kind, text, written_at, buttons=buttons,
                                   media_id=media_id, message_id=message_id)
        return Written(Line(line_id, HER, kind, text, buttons, media_id, mime_type, written_at), new=True)

    def _sent_again(self, connection: sqlite3.Connection, line: Line) -> Line:
        """Her line for a message her page sent again, its time moved on to now: she has just sent it, so the idle
        clean-up counts it as new. In the same step that found it, so a delete of her idle chat either comes first,
        and the page's message is written afresh, or sees it and keeps her chat. Found but left as it was, the line
        let a delete take her chat, file and all, just before her message was kept for the bot (CodeRabbit on #9)."""
        written_at = self._now()
        connection.execute("UPDATE web_lines SET written_at = ? WHERE id = ?", (written_at, line.id))
        return replace(line, written_at=written_at)

    def take_back(self, maker_id: str, message_id: str) -> None:
        """Her line out of her chat again, with its file: the bot did not take her message."""
        with self._db.transaction() as connection:
            found = connection.execute("SELECT media_id FROM web_lines WHERE maker_id = ? AND message_id = ?",
                                       (maker_id, message_id)).fetchall()
            connection.execute("DELETE FROM web_lines WHERE maker_id = ? AND message_id = ?", (maker_id, message_id))
            for (media_id,) in found:
                connection.execute("DELETE FROM web_media WHERE media_id = ? AND maker_id = ?", (media_id, maker_id))

    def lines(self, maker_id: str, after: int = 0, limit: int = LINES_PER_READ) -> Chat:
        """Her lines after line `after`, in order, `limit` at most, and her chat's first line, read in one statement:
        read one after the other, a page of her deleted chat could come with her new chat's first line, and the
        page would show deleted lines (CodeRabbit, 5 Dec). With no line after `after`, the one row is all NULL
        but the first line."""
        rows = self._db.rows(
            f"WITH page AS ({_LINE_COLUMNS} WHERE line.maker_id = ? AND line.id > ? ORDER BY line.id LIMIT ?) "
            "SELECT (SELECT MIN(id) FROM web_lines WHERE maker_id = ?), page.* FROM (SELECT 1) "
            "LEFT JOIN page ON 1 ORDER BY page.id", (maker_id, after, limit + 1, maker_id))
        first, page = rows[0][0], [row[1:] for row in rows if row[1] is not None]
        return Chat(first, tuple(_line(row) for row in page[:limit]), more=len(page) > limit)

    def media(self, maker_id: str, media_id: str) -> Media | None:
        """One file of her chat, hers or one sent to her; None for any other maker's, or none at all."""
        found = self._db.rows("SELECT mime_type, data FROM web_media WHERE media_id = ? AND maker_id = ?",
                              (media_id, maker_id))
        return Media(media_id, found[0][0], bytes(found[0][1])) if found else None

    def started(self, maker_id: str) -> bool:
        """Whether her chat has any line yet; the routes count the chats each network address starts."""
        return bool(self._db.rows("SELECT 1 FROM web_lines WHERE maker_id = ? LIMIT 1", (maker_id,)))

    def uploads(self, maker_id: str) -> int:
        [(count,)] = self._db.rows("SELECT COUNT(*) FROM web_media WHERE maker_id = ? AND side = ?", (maker_id, HER))
        return int(count)

    def stored_bytes(self) -> int:
        """Every web file's size together, for the uploads' cap and the helper console."""
        [(total,)] = self._db.rows("SELECT COALESCE(SUM(size), 0) FROM web_media")
        return int(total)

    # ---------- for the helper console ----------

    def send_from_helper(self, to: str, text: str) -> str:
        """A café helper's words in her chat, written as they were typed."""
        if not text:
            raise PermanentError(f"{SERVICE}: a message needs words")
        return self._write(to, TEXT, text, side=HELPER)

    def last_lines(self, maker_id: str, count: int) -> tuple[Line, ...]:
        """Her chat's last `count` lines, oldest first."""
        rows = self._db.rows(f"{_LINE_COLUMNS} WHERE line.maker_id = ? ORDER BY line.id DESC LIMIT ?",
                             (maker_id, count))
        return tuple(_line(row) for row in reversed(rows))

    @property
    def max_bytes(self) -> int:
        """How much the web chat's files may fill together; past it, uploads stop."""
        return self._total_bytes

    # ---------- inside ----------

    def _write(self, to: str, kind: str, text: str, buttons: Sequence[OutgoingButton] = (),
               upload: Media | None = None, side: str = ANGATLO) -> str:
        if not self.reaches(to):
            raise PermanentError(f"{SERVICE}: not a web chat maker")
        with self._db.transaction() as connection:
            media_id = self._keep(connection, to, side, upload) if upload is not None else ""
            line = self._insert(connection, to, side, kind, text, self._now(), buttons=buttons, media_id=media_id)
        return str(line)

    def _check_room(self, connection: sqlite3.Connection, maker_id: str, size: int) -> None:
        [(files, kept)] = connection.execute("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM web_media "
                                             "WHERE maker_id = ? AND side = ?", (maker_id, HER)).fetchall()
        if files >= self._uploads_per_maker or kept + size > self._bytes_per_maker:
            raise UploadRefused("her_uploads")
        [(stored,)] = connection.execute("SELECT COALESCE(SUM(size), 0) FROM web_media").fetchall()
        if stored + size > self._total_bytes:
            raise UploadRefused("all_uploads")

    def _keep(self, connection: sqlite3.Connection, maker_id: str, side: str, upload: Media) -> str:
        media_id = secrets.token_urlsafe(16)
        connection.execute("INSERT INTO web_media (media_id, maker_id, side, mime_type, size, data, kept_at) "
                           "VALUES (?, ?, ?, ?, ?, ?, ?)",
                           (media_id, maker_id, side, upload.mime_type, len(upload.data), upload.data, self._now()))
        return media_id

    def _insert(self, connection: sqlite3.Connection, maker_id: str, side: str, kind: str, text: str,
                written_at: str, buttons: Sequence[OutgoingButton] = (), media_id: str = "",
                message_id: str | None = None) -> int:
        cursor = connection.execute(
            "INSERT INTO web_lines (maker_id, message_id, side, kind, body, buttons, media_id, written_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (maker_id, message_id, side, kind, text,
             json.dumps([[button.id, button.title] for button in buttons], ensure_ascii=False), media_id, written_at))
        return int(cursor.lastrowid or 0)

    def _now(self) -> str:
        return self._clock().isoformat()


def _line(row: tuple[Any, ...]) -> Line:
    line_id, side, kind, body, buttons, media_id, mime_type, written_at = row
    return Line(line_id, side, kind, body, tuple(OutgoingButton(i, t) for i, t in json.loads(buttons)),
                media_id, mime_type, written_at)
