"""SQLite persistence for scraped messages and scrape runs."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

from .models import ChatInfo, MessageRecord
from .timeparse import format_datetime

_SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    chat_id     INTEGER PRIMARY KEY,
    title       TEXT,
    username    TEXT,
    chat_type   TEXT,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    chat_id           INTEGER NOT NULL,
    message_id        INTEGER NOT NULL,
    date              TEXT NOT NULL,
    chat_title        TEXT,
    chat_username     TEXT,
    chat_type         TEXT,
    sender_id         INTEGER,
    sender_name       TEXT,
    sender_username   TEXT,
    text              TEXT NOT NULL DEFAULT '',
    reply_to_msg_id   INTEGER,
    forward_from_id   INTEGER,
    forward_from_name TEXT,
    media_type        TEXT,
    media_path        TEXT,
    media_size        INTEGER,
    media_filename    TEXT,
    mime_type         TEXT,
    views             INTEGER,
    forwards          INTEGER,
    grouped_id        INTEGER,
    via_bot_id        INTEGER,
    is_service        INTEGER NOT NULL DEFAULT 0,
    is_out            INTEGER NOT NULL DEFAULT 0,
    last_run_id       INTEGER,
    PRIMARY KEY (chat_id, message_id)
);

CREATE INDEX IF NOT EXISTS idx_messages_date ON messages(date);
CREATE INDEX IF NOT EXISTS idx_messages_sender ON messages(sender_id);
CREATE INDEX IF NOT EXISTS idx_messages_run ON messages(last_run_id);

CREATE TABLE IF NOT EXISTS scrape_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    target      TEXT,
    chat_id     INTEGER,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    scanned     INTEGER NOT NULL DEFAULT 0,
    matched     INTEGER NOT NULL DEFAULT 0,
    saved       INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'running',
    filter_json TEXT
);
"""

_COLUMNS = (
    "chat_id",
    "message_id",
    "date",
    "chat_title",
    "chat_username",
    "chat_type",
    "sender_id",
    "sender_name",
    "sender_username",
    "text",
    "reply_to_msg_id",
    "forward_from_id",
    "forward_from_name",
    "media_type",
    "media_path",
    "media_size",
    "media_filename",
    "mime_type",
    "views",
    "forwards",
    "grouped_id",
    "via_bot_id",
    "is_service",
    "is_out",
    "last_run_id",
)


class Store:
    """Small wrapper around a SQLite connection with idempotent upserts."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(_SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- chats -----------------------------------------------------------
    def upsert_chat(self, chat: ChatInfo) -> None:
        self.conn.execute(
            """
            INSERT INTO chats (chat_id, title, username, chat_type, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                title = COALESCE(excluded.title, chats.title),
                username = COALESCE(excluded.username, chats.username),
                chat_type = COALESCE(excluded.chat_type, chats.chat_type),
                updated_at = excluded.updated_at
            """,
            (
                chat.chat_id,
                chat.title,
                chat.username,
                chat.chat_type,
                _now_iso(),
            ),
        )
        self.conn.commit()

    def list_chats(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT c.*, COUNT(m.message_id) AS message_count,
                   MAX(m.date) AS last_message_at
            FROM chats c
            LEFT JOIN messages m ON m.chat_id = c.chat_id
            GROUP BY c.chat_id
            ORDER BY c.title COLLATE NOCASE
            """
        ).fetchall()
        return [dict(row) for row in rows]

    # -- runs ------------------------------------------------------------
    def start_run(
        self,
        target: str,
        chat_id: int | None,
        filter_payload: dict[str, Any] | None = None,
    ) -> int:
        cursor = self.conn.execute(
            """
            INSERT INTO scrape_runs (target, chat_id, started_at, filter_json)
            VALUES (?, ?, ?, ?)
            """,
            (
                target,
                chat_id,
                _now_iso(),
                json.dumps(filter_payload, default=str, ensure_ascii=False)
                if filter_payload
                else None,
            ),
        )
        self.conn.commit()
        return int(cursor.lastrowid)

    def finish_run(
        self,
        run_id: int,
        *,
        scanned: int,
        matched: int,
        saved: int,
        status: str = "ok",
    ) -> None:
        self.conn.execute(
            """
            UPDATE scrape_runs
            SET finished_at = ?, scanned = ?, matched = ?, saved = ?, status = ?
            WHERE id = ?
            """,
            (_now_iso(), scanned, matched, saved, status, run_id),
        )
        self.conn.commit()

    # -- messages --------------------------------------------------------
    def upsert_messages(
        self, records: Iterable[MessageRecord], *, run_id: int | None = None
    ) -> int:
        """Insert or update records. Returns the number of records processed."""
        rows: list[tuple[Any, ...]] = []
        for record in records:
            row = record.to_row()
            row["last_run_id"] = run_id
            row["is_service"] = int(row["is_service"])
            row["is_out"] = int(row["is_out"])
            rows.append(tuple(row.get(column) for column in _COLUMNS))
        if not rows:
            return 0

        placeholders = ", ".join("?" for _ in _COLUMNS)
        updates = ", ".join(
            f"{column} = excluded.{column}"
            for column in _COLUMNS
            if column not in {"chat_id", "message_id", "media_path", "last_run_id"}
        )
        self.conn.executemany(
            f"""
            INSERT INTO messages ({", ".join(_COLUMNS)})
            VALUES ({placeholders})
            ON CONFLICT(chat_id, message_id) DO UPDATE SET
                {updates},
                media_path = COALESCE(excluded.media_path, messages.media_path),
                last_run_id = COALESCE(excluded.last_run_id, messages.last_run_id)
            """,
            rows,
        )
        self.conn.commit()
        return len(rows)

    def iter_records(
        self,
        *,
        run_id: int | None = None,
        chat_id: int | None = None,
        order: str = "asc",
    ) -> Iterator[MessageRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if run_id is not None:
            clauses.append("last_run_id = ?")
            params.append(run_id)
        if chat_id is not None:
            clauses.append("chat_id = ?")
            params.append(chat_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        direction = "DESC" if order.lower() == "desc" else "ASC"
        cursor = self.conn.execute(
            f"SELECT * FROM messages {where} ORDER BY date {direction}, message_id {direction}",
            params,
        )
        for row in cursor:
            data = dict(row)
            data.pop("last_run_id", None)
            yield MessageRecord.from_row(data)

    def count_records(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0])

    def stats(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT chat_id, chat_title, chat_username,
                   COUNT(*) AS messages,
                   MIN(date) AS first_message_at,
                   MAX(date) AS last_message_at
            FROM messages
            GROUP BY chat_id
            ORDER BY messages DESC
            """
        ).fetchall()
        return [dict(row) for row in rows]


def _now_iso() -> str:
    return format_datetime(datetime.now(timezone.utc)) or ""
