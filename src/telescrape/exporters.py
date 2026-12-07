"""Export scraped messages as JSON, JSONL, CSV or a plain table."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import Iterable, Sequence, TextIO

from .models import EXPORT_COLUMNS, MessageRecord

FORMATS = ("json", "jsonl", "csv", "table")
_EXTENSIONS = {".json": "json", ".jsonl": "jsonl", ".ndjson": "jsonl", ".csv": "csv"}


def infer_format(path: str | Path) -> str:
    suffix = Path(path).suffix.lower()
    return _EXTENSIONS.get(suffix, "jsonl")


def export_records(
    records: Iterable[MessageRecord],
    *,
    fmt: str = "jsonl",
    output: str | Path | None = None,
    columns: Sequence[str] | None = None,
) -> int:
    """Write records and return the number written.

    ``output=None`` or ``"-"`` writes to stdout.
    """
    fmt = fmt.lower()
    if fmt not in FORMATS:
        raise ValueError(f"unsupported export format: {fmt}")
    columns = tuple(columns or EXPORT_COLUMNS)

    if output is None or str(output) == "-":
        return _write(records, fmt, columns, sys.stdout, close=False)

    path = Path(output).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        return _write(records, fmt, columns, handle, close=False)


def _write(
    records: Iterable[MessageRecord],
    fmt: str,
    columns: Sequence[str],
    handle: TextIO,
    *,
    close: bool,
) -> int:
    try:
        if fmt == "json":
            return _write_json(records, columns, handle)
        if fmt == "jsonl":
            return _write_jsonl(records, columns, handle)
        if fmt == "csv":
            return _write_csv(records, columns, handle)
        if fmt == "table":
            return _write_table(records, columns, handle)
        raise ValueError(f"unsupported export format: {fmt}")
    finally:
        if close:
            handle.close()


def _write_json(
    records: Iterable[MessageRecord], columns: Sequence[str], handle: TextIO
) -> int:
    count = 0
    handle.write("[")
    for record in records:
        if count:
            handle.write(",")
        handle.write("\n  ")
        handle.write(json.dumps(record.to_export(columns), ensure_ascii=False))
        count += 1
    if count:
        handle.write("\n")
    handle.write("]\n")
    return count


def _write_jsonl(
    records: Iterable[MessageRecord], columns: Sequence[str], handle: TextIO
) -> int:
    count = 0
    for record in records:
        handle.write(json.dumps(record.to_export(columns), ensure_ascii=False))
        handle.write("\n")
        count += 1
    return count


def _write_csv(
    records: Iterable[MessageRecord], columns: Sequence[str], handle: TextIO
) -> int:
    writer = csv.DictWriter(handle, fieldnames=list(columns), extrasaction="ignore")
    writer.writeheader()
    count = 0
    for record in records:
        writer.writerow(record.to_export(columns))
        count += 1
    return count


def _write_table(
    records: Iterable[MessageRecord], columns: Sequence[str], handle: TextIO
) -> int:
    # A focused table is far more readable than all 17 columns in a terminal.
    table_columns = [
        column
        for column in ("message_id", "date", "sender_name", "text", "media_type")
        if column in columns
    ]
    rows: list[list[str]] = []
    for record in records:
        exported = record.to_export(columns)
        values = []
        for column in table_columns:
            value = exported.get(column)
            text = "" if value is None else str(value)
            if column == "text" and len(text) > 80:
                text = text[:77] + "..."
            if column == "date" and len(text) >= 19:
                text = text[:19].replace("T", " ")
            values.append(text.replace("\n", " "))
        rows.append(values)

    headers = [column.replace("_", " ").title() for column in table_columns]
    widths = [len(header) for header in headers]
    for row in rows:
        for index, value in enumerate(row):
            widths[index] = max(widths[index], len(value))

    handle.write("  ".join(header.ljust(widths[i]) for i, header in enumerate(headers)))
    handle.write("\n")
    handle.write("  ".join("-" * width for width in widths))
    handle.write("\n")
    for row in rows:
        handle.write("  ".join(value.ljust(widths[i]) for i, value in enumerate(row)))
        handle.write("\n")
    return len(rows)
