"""Telethon integration: login, chat resolution and message conversion."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from telethon import TelegramClient
from telethon.tl.types import Channel, Chat, User
from telethon.utils import get_display_name, get_peer_id

from .config import Settings, require_credentials
from .models import ChatInfo, MessageRecord
from .timeparse import ensure_utc


class TelegramAccessError(RuntimeError):
    """Raised when Telegram cannot be reached or the session is invalid."""


@dataclass(slots=True)
class DialogInfo:
    chat_id: int
    title: str
    username: str | None
    chat_type: str
    unread_count: int
    last_message_at: datetime | None


def create_client(settings: Settings) -> TelegramClient:
    settings = require_credentials(settings)
    assert settings.api_id and settings.api_hash and settings.session_path
    session_path = Path(settings.session_path)
    session_path.parent.mkdir(parents=True, exist_ok=True)
    return TelegramClient(
        str(session_path),
        settings.api_id,
        settings.api_hash,
        device_model="TeleScrape",
        system_version="1.0",
        app_version="0.1.0",
        flood_sleep_threshold=300,
        connection_retries=5,
        retry_delay=2,
        timeout=30,
    )


async def login(settings: Settings, *, phone: str | None = None, password: str | None = None) -> Any:
    client = create_client(settings)
    try:
        await client.start(phone=phone or None, password=password or None)
        me = await client.get_me()
        if me is None:
            raise TelegramAccessError("Telegram login did not return a user account")
        return me
    finally:
        await client.disconnect()


async def open_client(settings: Settings) -> TelegramClient:
    client = create_client(settings)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            raise TelegramAccessError(
                "Telegram session is not authorized. Run `telescrape login` first."
            )
        return client
    except Exception:
        await client.disconnect()
        raise


def normalize_target(target: str) -> str | int:
    """Turn t.me links into a username or marked channel ID."""
    text = target.strip()
    parsed = urlparse(text if "://" in text else f"https://{text}")
    host = parsed.netloc.lower()
    if host in {"t.me", "telegram.me", "www.t.me", "www.telegram.me"}:
        parts = [part for part in parsed.path.split("/") if part]
        if not parts:
            raise TelegramAccessError(f"invalid Telegram link: {target}")
        if parts[0] == "s" and len(parts) > 1:
            parts = parts[1:]
        if parts[0] == "c" and len(parts) > 1:
            raw = parts[1]
            if raw.isdigit():
                return int(f"-100{raw}")
            raise TelegramAccessError(f"invalid private channel link: {target}")
        if parts[0].startswith("+") or parts[0] == "joinchat":
            raise TelegramAccessError(
                "invite links are not supported directly; join the group with the "
                "Telegram app first, then pass the group's title or @username"
            )
        return parts[0]

    if text.lstrip("-").isdigit():
        return int(text)
    return text.lstrip("@") or text


async def resolve_chat(client: TelegramClient, target: str) -> Any:
    normalized = normalize_target(target)
    try:
        return await client.get_entity(normalized)
    except Exception as first_error:
        # Fall back to scanning the user's dialogs. This handles numeric IDs
        # that Telethon has not cached an access hash for yet.
        needle = str(normalized).lstrip("@").casefold()
        async for dialog in client.iter_dialogs():
            entity = dialog.entity
            values = {
                str(get_peer_id(entity)),
                str(getattr(entity, "id", "")),
                (getattr(entity, "username", "") or "").casefold(),
                (get_display_name(entity) or "").casefold(),
            }
            if needle in values:
                return entity
        raise TelegramAccessError(
            f"cannot resolve chat {target!r}: {first_error}. "
            "Use `telescrape chats` to find a chat you can access."
        ) from first_error


def chat_info(entity: Any) -> ChatInfo:
    if isinstance(entity, User):
        chat_type = "private"
    elif isinstance(entity, Chat):
        chat_type = "group"
    elif isinstance(entity, Channel):
        chat_type = "supergroup" if entity.megagroup else "channel"
    else:
        chat_type = type(entity).__name__.lower()

    return ChatInfo(
        chat_id=get_peer_id(entity),
        title=get_display_name(entity) or None,
        username=getattr(entity, "username", None),
        chat_type=chat_type,
    )


def dialog_info(dialog: Any) -> DialogInfo:
    info = chat_info(dialog.entity)
    return DialogInfo(
        chat_id=info.chat_id,
        title=info.title or "",
        username=info.username,
        chat_type=info.chat_type or "unknown",
        unread_count=int(getattr(dialog, "unread_count", 0) or 0),
        last_message_at=getattr(dialog, "date", None),
    )


async def list_dialogs(
    client: TelegramClient, *, limit: int | None = None, search: str | None = None
) -> list[DialogInfo]:
    needle = (search or "").casefold()
    results: list[DialogInfo] = []
    async for dialog in client.iter_dialogs(limit=None if needle else limit):
        info = dialog_info(dialog)
        if needle and needle not in f"{info.title} {info.username or ''}".casefold():
            continue
        results.append(info)
        if limit is not None and len(results) >= limit:
            break
    return results


def detect_media_type(message: Any) -> str | None:
    checks = (
        ("web_preview", "web_preview"),
        ("photo", "photo"),
        ("poll", "poll"),
        ("geo", "location"),
        ("contact", "contact"),
        ("sticker", "sticker"),
        ("gif", "gif"),
        ("video_note", "video_note"),
        ("voice", "voice"),
        ("video", "video"),
        ("audio", "audio"),
        ("document", "document"),
    )
    for attribute, name in checks:
        value = getattr(message, attribute, None)
        if value:
            return name
    return None


def _file_attr(message: Any, name: str) -> Any:
    file = getattr(message, "file", None)
    return getattr(file, name, None) if file else None


def _sender_name(sender: Any) -> str | None:
    if sender is None:
        return None
    try:
        name = get_display_name(sender)
    except Exception:
        name = None
    return name or getattr(sender, "title", None)


def _peer_id(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, int):
        return value
    for attribute in ("user_id", "channel_id", "chat_id"):
        candidate = getattr(value, attribute, None)
        if candidate is not None:
            return int(candidate)
    return None


def message_to_record(message: Any, chat: ChatInfo) -> MessageRecord:
    sender = getattr(message, "sender", None)
    reply_to_msg_id = getattr(message, "reply_to_msg_id", None)
    if reply_to_msg_id is None:
        reply_to = getattr(message, "reply_to", None)
        reply_to_msg_id = getattr(reply_to, "reply_to_msg_id", None) if reply_to else None

    forward = getattr(message, "forward", None)
    forward_from_id = _peer_id(getattr(forward, "from_id", None)) if forward else None
    forward_from_name = getattr(forward, "from_name", None) if forward else None

    media_type = detect_media_type(message)
    text = getattr(message, "message", None) or getattr(message, "text", None) or ""
    date = getattr(message, "date", None)
    if date is None:
        raise ValueError(f"message {getattr(message, 'id', '?')} has no date")

    return MessageRecord(
        chat_id=chat.chat_id,
        chat_title=chat.title,
        chat_username=chat.username,
        chat_type=chat.chat_type,
        message_id=int(message.id),
        date=ensure_utc(date),
        sender_id=getattr(message, "sender_id", None),
        sender_name=_sender_name(sender),
        sender_username=getattr(sender, "username", None),
        text=text,
        reply_to_msg_id=reply_to_msg_id,
        forward_from_id=forward_from_id,
        forward_from_name=forward_from_name,
        media_type=media_type,
        media_size=_file_attr(message, "size"),
        media_filename=_file_attr(message, "name"),
        mime_type=_file_attr(message, "mime_type"),
        views=getattr(message, "views", None),
        forwards=getattr(message, "forwards", None),
        grouped_id=getattr(message, "grouped_id", None),
        via_bot_id=getattr(message, "via_bot_id", None),
        is_service=getattr(message, "action", None) is not None,
        is_out=bool(getattr(message, "out", False)),
    )
