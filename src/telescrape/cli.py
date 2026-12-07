"""Command-line interface for TeleScrape."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, Iterator

from . import __version__
from .config import (
    ConfigError,
    require_credentials,
    resolve_settings,
    save_config,
)
from .db import Store
from .exporters import FORMATS, export_records, infer_format
from .filters import FilterError, MessageFilter
from .models import EXPORT_COLUMNS, MessageRecord
from .scraper import ScrapeOptions, ScrapeResult, scrape_chat
from .telegram import (
    TelegramAccessError,
    list_dialogs,
    login,
    open_client,
)
from .timeparse import TimeParseError, format_datetime, parse_datetime

MEDIA_TYPES = (
    "photo",
    "video",
    "document",
    "audio",
    "voice",
    "sticker",
    "gif",
    "video_note",
    "contact",
    "location",
    "poll",
    "web_preview",
)
DEFAULT_DB = "telescrape.db"


# --------------------------------------------------------------------------- #
# Parser
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="telescrape",
        description="Scrape Telegram chats/groups into SQLite and export filtered messages.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    _add_login_parser(subparsers)
    _add_chats_parser(subparsers)
    _add_scrape_parser(subparsers)
    _add_query_parser(subparsers)
    _add_stats_parser(subparsers)
    return parser


def _add_login_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "login",
        help="Create/authorize a Telegram session",
        description=(
            "Log in with your Telegram account. Create API credentials at "
            "https://my.telegram.org/apps first."
        ),
    )
    parser.add_argument("--api-id", type=int, help="Telegram API ID (saved to config.toml)")
    parser.add_argument("--api-hash", help="Telegram API hash (saved to config.toml)")
    parser.add_argument("--phone", help="Phone number in international format")
    parser.add_argument("--password", help="Two-step verification password, if enabled")
    parser.add_argument("--session", help="Session file path override")
    parser.add_argument("--config", help="Config file path override")
    parser.add_argument("--no-save", action="store_true", help="Do not write credentials to config.toml")
    parser.set_defaults(func=cmd_login)


def _add_chats_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "chats",
        help="List your dialogs (groups, channels, private chats)",
    )
    parser.add_argument("--limit", type=int, default=50, help="Maximum dialogs to show (default: 50)")
    parser.add_argument("--all", action="store_true", help="List every dialog")
    parser.add_argument("--search", help="Filter by title or @username")
    parser.add_argument("--json", action="store_true", help="Emit JSON")
    parser.add_argument("--session", help="Session file path override")
    parser.add_argument("--config", help="Config file path override")
    parser.set_defaults(func=cmd_chats)


def _add_filter_args(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("message filters")
    group.add_argument(
        "-k",
        "--keyword",
        action="append",
        default=[],
        metavar="TEXT",
        help="Only messages containing TEXT; repeat for multiple keywords",
    )
    group.add_argument(
        "--keyword-mode",
        choices=("any", "all"),
        default="any",
        help="How multiple --keyword values combine (default: any)",
    )
    group.add_argument("--regex", action="store_true", help="Treat keywords as regular expressions")
    group.add_argument(
        "--case-sensitive", action="store_true", help="Case-sensitive keyword matching"
    )
    group.add_argument(
        "--exclude-keyword",
        action="append",
        default=[],
        metavar="TEXT",
        help="Exclude messages containing TEXT; repeatable",
    )
    group.add_argument(
        "-u",
        "--sender",
        action="append",
        default=[],
        metavar="WHO",
        help="Sender numeric ID, @username or display name; repeatable",
    )
    group.add_argument(
        "--sender-name",
        action="append",
        default=[],
        metavar="TEXT",
        help="Sender display name must contain TEXT; repeatable",
    )
    group.add_argument(
        "--exclude-sender",
        action="append",
        default=[],
        metavar="WHO",
        help="Exclude a sender numeric ID, @username or display name",
    )
    group.add_argument("--since", metavar="DATE", help="Start date (inclusive): ISO date or 7d")
    group.add_argument("--until", metavar="DATE", help="End date (inclusive): ISO date or 12h")
    media = group.add_mutually_exclusive_group()
    media.add_argument(
        "--media", dest="has_media", action="store_true", help="Only messages with media"
    )
    media.add_argument(
        "--no-media", dest="has_media", action="store_false", help="Only text messages"
    )
    parser.set_defaults(has_media=None)
    group.add_argument(
        "--media-type",
        action="append",
        default=[],
        choices=MEDIA_TYPES,
        help="Only this media type; repeatable",
    )
    group.add_argument("--min-length", type=int, metavar="N", help="Minimum text length")
    group.add_argument("--max-length", type=int, metavar="N", help="Maximum text length")
    group.add_argument(
        "--include-service",
        action="store_true",
        help="Include join/leave/pin service messages (excluded by default)",
    )
    group.add_argument(
        "--replies-only", action="store_true", help="Only messages that reply to another message"
    )


def _add_scrape_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "scrape",
        help="Download messages from a chat/group/channel",
        description=(
            "Download messages into SQLite. Filters are applied while scraping; "
            "matching messages are exported when --output is given."
        ),
    )
    parser.add_argument(
        "target",
        help="Chat target: @username, t.me link, numeric ID, or a title from `telescrape chats`",
    )
    _add_filter_args(parser)
    scan = parser.add_argument_group("scanning")
    scan.add_argument(
        "--limit",
        type=int,
        metavar="N",
        help="Maximum messages to scan (default: all history)",
    )
    scan.add_argument(
        "--max-results",
        type=int,
        metavar="N",
        help="Stop after N messages match the filters",
    )
    scan.add_argument(
        "--reverse",
        action="store_true",
        help="Scan oldest to newest (default: newest to oldest)",
    )
    scan.add_argument(
        "--offset-id",
        type=int,
        help="Start after this message ID (Telethon pagination)",
    )
    scan.add_argument("--min-id", type=int, help="Only messages with ID greater than this")
    scan.add_argument("--max-id", type=int, help="Only messages with ID lower than this")
    scan.add_argument(
        "--wait",
        type=float,
        default=0.0,
        metavar="SECONDS",
        help="Delay between history requests (default: 0)",
    )
    scan.add_argument(
        "--batch-size", type=int, default=100, help="SQLite batch size (default: 100)"
    )
    output = parser.add_argument_group("output")
    output.add_argument(
        "--db",
        default=DEFAULT_DB,
        metavar="PATH",
        help=f"SQLite database path (default: {DEFAULT_DB})",
    )
    output.add_argument(
        "--output",
        metavar="PATH",
        help="Export matching messages to PATH ('-' for stdout)",
    )
    output.add_argument(
        "--format",
        choices=FORMATS,
        help="Export format; inferred from --output extension (default: jsonl)",
    )
    output.add_argument(
        "--columns",
        metavar="A,B,C",
        help="Comma-separated export columns (default: all standard columns)",
    )
    output.add_argument("--quiet", action="store_true", help="Suppress progress messages")
    dl = parser.add_argument_group("media")
    dl.add_argument(
        "--media-dir",
        metavar="DIR",
        help="Download attachments into DIR/chat-title/ (off by default)",
    )
    dl.add_argument(
        "--media-max-size",
        type=float,
        metavar="MB",
        help="Do not download attachments larger than MB",
    )
    parser.add_argument("--session", help="Session file path override")
    parser.add_argument("--config", help="Config file path override")
    parser.set_defaults(func=cmd_scrape)


def _add_query_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "query",
        help="Filter/export already-scraped messages (no Telegram login needed)",
    )
    parser.add_argument("chat", nargs="?", help="Optional chat filter: ID, @username or title")
    _add_filter_args(parser)
    parser.add_argument("--db", default=DEFAULT_DB, metavar="PATH", help="SQLite database path")
    parser.add_argument(
        "--output",
        default="-",
        metavar="PATH",
        help="Output path (default: stdout)",
    )
    parser.add_argument("--format", choices=FORMATS, help="Export format")
    parser.add_argument("--columns", metavar="A,B,C", help="Comma-separated export columns")
    parser.add_argument(
        "--order", choices=("asc", "desc"), default="asc", help="Chronological order"
    )
    parser.add_argument(
        "--limit", type=int, metavar="N", help="Maximum matching messages to output"
    )
    parser.set_defaults(func=cmd_query)


def _add_stats_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser("stats", help="Show stored message counts per chat")
    parser.add_argument("--db", default=DEFAULT_DB, metavar="PATH", help="SQLite database path")
    parser.add_argument("--json", action="store_true", help="Emit JSON")
    parser.set_defaults(func=cmd_stats)


# --------------------------------------------------------------------------- #
# Filter / output helpers
# --------------------------------------------------------------------------- #
def _build_filter(args: argparse.Namespace) -> MessageFilter:
    since = parse_datetime(args.since) if args.since else None
    until = parse_datetime(args.until, end_of_day=True) if args.until else None
    return MessageFilter(
        keywords=list(args.keyword or []),
        keyword_mode=args.keyword_mode,
        regex=args.regex,
        case_sensitive=args.case_sensitive,
        exclude_keywords=list(args.exclude_keyword or []),
        senders=list(args.sender or []),
        sender_names=list(args.sender_name or []),
        exclude_senders=list(args.exclude_sender or []),
        since=since,
        until=until,
        has_media=args.has_media,
        media_types=set(args.media_type or []) or None,
        min_length=args.min_length,
        max_length=args.max_length,
        include_service=args.include_service,
        replies_only=args.replies_only,
    )


def _columns(value: str | None) -> tuple[str, ...] | None:
    if not value:
        return None
    columns = tuple(item.strip() for item in value.split(",") if item.strip())
    invalid = [item for item in columns if item not in EXPORT_COLUMNS]
    if invalid:
        raise ValueError(
            f"unknown export column(s): {', '.join(invalid)}. "
            f"Available: {', '.join(EXPORT_COLUMNS)}"
        )
    return columns or None


def _progress(scanned: int, matched: int) -> None:
    print(
        f"\r  scanned {scanned:,} messages, matched {matched:,}...",
        end="",
        file=sys.stderr,
        flush=True,
    )


def _print_summary(result: ScrapeResult, db_path: str, quiet: bool) -> None:
    if not quiet:
        print("\r" + " " * 60 + "\r", end="", file=sys.stderr)
    title = result.chat.title or str(result.chat.chat_id)
    print(
        f"Scraped {title}: scanned {result.scanned:,}, matched {result.matched:,}, "
        f"saved {result.saved:,} (run {result.run_id}, db {db_path})",
        file=sys.stderr,
    )
    if result.errors:
        print(f"  skipped {result.errors} unreadable message(s)", file=sys.stderr)


def _chat_matches(record: MessageRecord, needle: str) -> bool:
    value = needle.strip().lstrip("@").casefold()
    if not value:
        return True
    candidates = {
        str(record.chat_id),
        str(record.chat_id).lstrip("-"),
        (record.chat_username or "").casefold(),
        (record.chat_title or "").casefold(),
    }
    if value in candidates:
        return True
    return value in (record.chat_title or "").casefold() or value in (
        record.chat_username or ""
    ).casefold()


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #
def cmd_login(args: argparse.Namespace) -> int:
    settings = resolve_settings(
        api_id=args.api_id,
        api_hash=args.api_hash,
        session=args.session,
        path=args.config,
    )

    if not settings.api_id:
        if not sys.stdin.isatty():
            raise ConfigError(
                "missing Telegram API ID; pass --api-id or set TELESCRAPE_API_ID"
            )
        settings.api_id = int(input("Telegram API ID: ").strip())
    if not settings.api_hash:
        if not sys.stdin.isatty():
            raise ConfigError(
                "missing Telegram API hash; pass --api-hash or set TELESCRAPE_API_HASH"
            )
        settings.api_hash = input("Telegram API hash: ").strip()
    if settings.session_path is None:
        from .config import default_session_path

        settings.session_path = default_session_path()
    require_credentials(settings)

    if (not sys.stdin.isatty()) and not args.phone:
        raise ConfigError("--phone is required when stdin is not interactive")

    try:
        me = asyncio.run(
            login(settings, phone=args.phone, password=args.password)
        )
    except Exception as exc:
        raise TelegramAccessError(f"login failed: {exc}") from exc

    if not args.no_save:
        path = save_config(settings, path=args.config)
        print(f"Credentials saved to {path}", file=sys.stderr)

    name = " ".join(
        part for part in (getattr(me, "first_name", None), getattr(me, "last_name", None)) if part
    )
    display_name = name or "unknown"
    print(
        f"Logged in as {display_name} "
        f"(id {getattr(me, 'id', '?')}, @{getattr(me, 'username', None) or '-'})"
    )
    print(f"Session: {settings.session_path}")
    return 0


def cmd_chats(args: argparse.Namespace) -> int:
    settings = resolve_settings(session=args.session, path=args.config)
    require_credentials(settings)
    limit = None if args.all else args.limit

    async def run() -> list[Any]:
        client = await open_client(settings)
        try:
            return await list_dialogs(client, limit=limit, search=args.search)
        finally:
            await client.disconnect()

    dialogs = asyncio.run(run())
    if args.json:
        payload = []
        for dialog in dialogs:
            payload.append(
                {
                    "chat_id": dialog.chat_id,
                    "title": dialog.title,
                    "username": dialog.username,
                    "type": dialog.chat_type,
                    "unread": dialog.unread_count,
                    "last_message_at": format_datetime(dialog.last_message_at),
                }
            )
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if not dialogs:
        print("No dialogs found.")
        return 0
    headers = ("ID", "TYPE", "TITLE", "USERNAME", "UNREAD", "LAST MESSAGE")
    rows = [
        (
            str(dialog.chat_id),
            dialog.chat_type,
            dialog.title,
            dialog.username or "-",
            str(dialog.unread_count),
            format_datetime(dialog.last_message_at) or "-",
        )
        for dialog in dialogs
    ]
    widths = [len(header) for header in headers]
    for row in rows:
        for index, value in enumerate(row):
            widths[index] = max(widths[index], len(value))
    print("  ".join(header.ljust(widths[i]) for i, header in enumerate(headers)))
    print("  ".join("-" * width for width in widths))
    for row in rows:
        print("  ".join(value.ljust(widths[i]) for i, value in enumerate(row)))
    print(f"\n{len(dialogs)} dialog(s)", file=sys.stderr)
    return 0


def cmd_scrape(args: argparse.Namespace) -> int:
    if args.limit is not None and args.limit <= 0:
        raise ValueError("--limit must be positive (omit it to scan all messages)")
    if args.max_results is not None and args.max_results <= 0:
        raise ValueError("--max-results must be positive")
    message_filter = _build_filter(args)
    columns = _columns(args.columns)
    output = args.output
    if output and args.format is None:
        fmt = infer_format(output) if output != "-" else "jsonl"
    else:
        fmt = args.format or "jsonl"

    settings = resolve_settings(session=args.session, path=args.config)
    require_credentials(settings)
    media_max_bytes = (
        int(args.media_max_size * 1024 * 1024) if args.media_max_size is not None else None
    )
    options = ScrapeOptions(
        limit=args.limit,
        max_results=args.max_results,
        reverse=args.reverse,
        wait_time=args.wait,
        offset_id=args.offset_id,
        min_id=args.min_id,
        max_id=args.max_id,
        media_dir=Path(args.media_dir).expanduser() if args.media_dir else None,
        media_max_bytes=media_max_bytes,
        batch_size=args.batch_size,
    )

    async def run() -> ScrapeResult:
        client = await open_client(settings)
        try:
            with Store(args.db) as store:
                return await scrape_chat(
                    client,
                    args.target,
                    message_filter,
                    store,
                    options,
                    on_progress=None if args.quiet else _progress,
                )
        finally:
            await client.disconnect()

    result = asyncio.run(run())
    _print_summary(result, args.db, args.quiet)

    if output:
        with Store(args.db) as store:
            count = export_records(
                store.iter_records(run_id=result.run_id, order="asc"),
                fmt=fmt,
                output=output,
                columns=columns,
            )
        destination = "stdout" if output == "-" else output
        print(f"Exported {count:,} message(s) to {destination} ({fmt})", file=sys.stderr)
    return 0


def cmd_query(args: argparse.Namespace) -> int:
    if args.limit is not None and args.limit <= 0:
        raise ValueError("--limit must be positive")
    message_filter = _build_filter(args)
    columns = _columns(args.columns)
    if args.format:
        fmt = args.format
    elif args.output == "-":
        fmt = "table"
    else:
        fmt = infer_format(args.output)

    db_path = Path(args.db)
    if not db_path.exists():
        raise FileNotFoundError(f"database not found: {db_path} (run `telescrape scrape` first)")

    with Store(args.db) as store:
        def records() -> Iterator[MessageRecord]:
            emitted = 0
            for record in store.iter_records(order=args.order):
                if args.chat and not _chat_matches(record, args.chat):
                    continue
                if not message_filter.matches(record):
                    continue
                yield record
                emitted += 1
                if args.limit is not None and emitted >= args.limit:
                    break

        count = export_records(records(), fmt=fmt, output=args.output, columns=columns)
    destination = "stdout" if args.output == "-" else args.output
    print(f"{count:,} message(s) -> {destination} ({fmt})", file=sys.stderr)
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    db_path = Path(args.db)
    if not db_path.exists():
        raise FileNotFoundError(f"database not found: {db_path} (run `telescrape scrape` first)")
    with Store(args.db) as store:
        stats = store.stats()
        total = store.count_records()
    if args.json:
        print(json.dumps({"total": total, "chats": stats}, ensure_ascii=False, indent=2))
        return 0
    if not stats:
        print("No messages stored.")
        return 0
    headers = ("CHAT ID", "MESSAGES", "FIRST MESSAGE", "LAST MESSAGE", "TITLE")
    rows = [
        (
            str(item["chat_id"]),
            str(item["messages"]),
            (item["first_message_at"] or "-")[:19].replace("T", " "),
            (item["last_message_at"] or "-")[:19].replace("T", " "),
            item["chat_title"] or item["chat_username"] or "-",
        )
        for item in stats
    ]
    widths = [len(header) for header in headers]
    for row in rows:
        for index, value in enumerate(row):
            widths[index] = max(widths[index], len(value))
    print("  ".join(header.ljust(widths[i]) for i, header in enumerate(headers)))
    print("  ".join("-" * width for width in widths))
    for row in rows:
        print("  ".join(value.ljust(widths[i]) for i, value in enumerate(row)))
    print(f"\nTotal: {total:,} message(s) across {len(stats)} chat(s)")
    return 0


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130
    except (ConfigError, FilterError, TimeParseError, TelegramAccessError, ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # pragma: no cover - unexpected runtime failure
        if os.environ.get("TELESCRAPE_DEBUG"):
            raise
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
