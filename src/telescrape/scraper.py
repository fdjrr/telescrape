"""Message scraping loop with filtering, batching and media downloads."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .db import Store
from .filters import MessageFilter
from .models import ChatInfo, MessageRecord
from .telegram import chat_info, message_to_record, resolve_chat


@dataclass(slots=True)
class ScrapeOptions:
    limit: int | None = None
    max_results: int | None = None
    reverse: bool = False
    wait_time: float = 0
    offset_id: int | None = None
    min_id: int | None = None
    max_id: int | None = None
    media_dir: Path | None = None
    media_max_bytes: int | None = None
    batch_size: int = 100


@dataclass(slots=True)
class ScrapeResult:
    run_id: int
    chat: ChatInfo
    scanned: int
    matched: int
    saved: int
    errors: int = 0


ProgressCallback = Callable[[int, int], None]


async def scrape_chat(
    client: Any,
    target: str,
    message_filter: MessageFilter,
    store: Store,
    options: ScrapeOptions,
    *,
    on_progress: ProgressCallback | None = None,
) -> ScrapeResult:
    entity = await resolve_chat(client, target)
    chat = chat_info(entity)
    store.upsert_chat(chat)
    run_id = store.start_run(target, chat.chat_id, _filter_payload(message_filter))

    kwargs: dict[str, Any] = {
        "limit": options.limit,
        "reverse": options.reverse,
        "wait_time": options.wait_time,
    }
    if options.offset_id is not None:
        kwargs["offset_id"] = options.offset_id
    if options.min_id is not None:
        kwargs["min_id"] = options.min_id
    if options.max_id is not None:
        kwargs["max_id"] = options.max_id

    scanned = matched = saved = errors = 0
    batch: list[MessageRecord] = []
    status = "error"
    try:
        async for message in client.iter_messages(entity, **kwargs):
            scanned += 1
            message_date = getattr(message, "date", None)
            if message_date is not None:
                if not options.reverse and message_filter.since and message_date < message_filter.since:
                    break
                if options.reverse and message_filter.until and message_date > message_filter.until:
                    break

            try:
                record = message_to_record(message, chat)
            except Exception:
                errors += 1
                continue

            if not message_filter.matches(record):
                if on_progress and scanned % 100 == 0:
                    on_progress(scanned, matched)
                continue

            matched += 1
            if options.media_dir is not None and record.media_type:
                await _download_media(message, chat, record, options)

            batch.append(record)
            if len(batch) >= options.batch_size:
                saved += store.upsert_messages(batch, run_id=run_id)
                batch.clear()

            if on_progress and (scanned % 100 == 0 or matched % 100 == 0):
                on_progress(scanned, matched)

            if options.max_results is not None and matched >= options.max_results:
                break

        if batch:
            saved += store.upsert_messages(batch, run_id=run_id)
        status = "ok"
    finally:
        store.finish_run(
            run_id,
            scanned=scanned,
            matched=matched,
            saved=saved,
            status=status,
        )

    return ScrapeResult(
        run_id=run_id,
        chat=chat,
        scanned=scanned,
        matched=matched,
        saved=saved,
        errors=errors,
    )


def _filter_payload(message_filter: MessageFilter) -> dict[str, Any]:
    return {
        "keywords": message_filter.keywords,
        "keyword_mode": message_filter.keyword_mode,
        "regex": message_filter.regex,
        "case_sensitive": message_filter.case_sensitive,
        "exclude_keywords": message_filter.exclude_keywords,
        "senders": message_filter.senders,
        "sender_names": message_filter.sender_names,
        "exclude_senders": message_filter.exclude_senders,
        "since": message_filter.since.isoformat() if message_filter.since else None,
        "until": message_filter.until.isoformat() if message_filter.until else None,
        "has_media": message_filter.has_media,
        "media_types": sorted(message_filter.media_types) if message_filter.media_types else None,
        "min_length": message_filter.min_length,
        "max_length": message_filter.max_length,
        "include_service": message_filter.include_service,
        "replies_only": message_filter.replies_only,
    }


async def _download_media(
    message: Any, chat: ChatInfo, record: MessageRecord, options: ScrapeOptions
) -> None:
    if options.media_dir is None:
        return
    if (
        options.media_max_bytes is not None
        and record.media_size is not None
        and record.media_size > options.media_max_bytes
    ):
        return

    target_dir = options.media_dir.expanduser() / _safe_name(chat.title or str(chat.chat_id))
    target_dir.mkdir(parents=True, exist_ok=True)

    original = Path(record.media_filename or "")
    extension = original.suffix or _message_extension(message)
    if len(extension) > 12 or not re.fullmatch(r"\.[A-Za-z0-9]+", extension):
        extension = ""
    if original.stem:
        filename = f"{record.message_id}_{_safe_name(original.stem)[:80]}{extension}"
    else:
        filename = f"{record.message_id}{extension}"

    destination = target_dir / filename
    if destination.exists():
        record.media_path = str(destination)
        return
    try:
        downloaded = await message.download_media(file=str(destination))
    except Exception:
        return
    if downloaded:
        record.media_path = str(Path(downloaded))


def _message_extension(message: Any) -> str:
    file = getattr(message, "file", None)
    extension = getattr(file, "ext", None) if file else None
    return extension or ""


def _safe_name(value: str) -> str:
    cleaned = re.sub(r"[^\w.\- ]+", "_", value, flags=re.UNICODE).strip(" .")
    return cleaned or "chat"
