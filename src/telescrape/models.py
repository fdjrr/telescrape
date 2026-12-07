"""Data models shared by the scraper, store and exporters."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

from .timeparse import format_datetime

# Columns written by ``Store`` and shown by default when exporting.
EXPORT_COLUMNS: tuple[str, ...] = (
    "chat_id",
    "chat_title",
    "chat_username",
    "message_id",
    "date",
    "sender_id",
    "sender_name",
    "sender_username",
    "text",
    "reply_to_msg_id",
    "media_type",
    "media_path",
    "media_size",
    "media_filename",
    "views",
    "forwards",
    "is_service",
)


@dataclass(slots=True)
class ChatInfo:
    chat_id: int
    title: str | None = None
    username: str | None = None
    chat_type: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class MessageRecord:
    chat_id: int
    message_id: int
    date: datetime
    chat_title: str | None = None
    chat_username: str | None = None
    chat_type: str | None = None
    sender_id: int | None = None
    sender_name: str | None = None
    sender_username: str | None = None
    text: str = ""
    reply_to_msg_id: int | None = None
    forward_from_id: int | None = None
    forward_from_name: str | None = None
    media_type: str | None = None
    media_path: str | None = None
    media_size: int | None = None
    media_filename: str | None = None
    mime_type: str | None = None
    views: int | None = None
    forwards: int | None = None
    grouped_id: int | None = None
    via_bot_id: int | None = None
    is_service: bool = False
    is_out: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.date.tzinfo is None:
            self.date = self.date.replace(tzinfo=timezone.utc)
        else:
            self.date = self.date.astimezone(timezone.utc)

    @property
    def date_iso(self) -> str:
        return format_datetime(self.date) or ""

    def to_row(self) -> dict[str, Any]:
        """Flat mapping used by the database."""
        row = asdict(self)
        row.pop("extra", None)
        row["date"] = self.date_iso
        return row

    def to_export(self, columns: tuple[str, ...] | list[str] = EXPORT_COLUMNS) -> dict[str, Any]:
        row = self.to_row()
        return {column: row.get(column) for column in columns}

    @classmethod
    def from_row(cls, row: Any) -> "MessageRecord":
        data = dict(row)
        date = data.pop("date")
        if isinstance(date, str):
            date = datetime.fromisoformat(date.replace("Z", "+00:00"))
        for flag in ("is_service", "is_out"):
            if flag in data:
                data[flag] = bool(data[flag])
        return cls(date=date, **data)
