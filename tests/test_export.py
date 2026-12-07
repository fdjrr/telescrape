from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path

from telescrape.exporters import export_records, infer_format
from telescrape.models import EXPORT_COLUMNS, MessageRecord


def records() -> list[MessageRecord]:
    return [
        MessageRecord(
            chat_id=-100123,
            chat_title="Grup Uji",
            chat_username="grupuji",
            chat_type="supergroup",
            message_id=1,
            date=datetime(2024, 1, 1, 10, tzinfo=timezone.utc),
            sender_id=111,
            sender_name="Alice",
            sender_username="alice",
            text='Hello, "world" — ünïcode',
        ),
        MessageRecord(
            chat_id=-100123,
            chat_title="Grup Uji",
            chat_username="grupuji",
            chat_type="supergroup",
            message_id=2,
            date=datetime(2024, 1, 2, 10, tzinfo=timezone.utc),
            sender_id=222,
            sender_name="Bob",
            sender_username="bob",
            text="Line one\nLine two",
            media_type="photo",
            media_path="/tmp/p.jpg",
        ),
    ]


def test_jsonl_export(tmp_path):
    path = tmp_path / "out.jsonl"
    count = export_records(records(), fmt="jsonl", output=path)
    assert count == 2
    lines = path.read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[0])["text"] == 'Hello, "world" — ünïcode'
    assert json.loads(lines[1])["media_type"] == "photo"


def test_json_export(tmp_path):
    path = tmp_path / "out.json"
    export_records(records(), fmt="json", output=path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert [item["message_id"] for item in payload] == [1, 2]
    assert payload[0]["chat_title"] == "Grup Uji"


def test_csv_export_round_trip(tmp_path):
    path = tmp_path / "out.csv"
    export_records(records(), fmt="csv", output=path)
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["message_id"] == "1"
    assert rows[1]["text"] == "Line one\nLine two"
    assert rows[0]["date"] == "2024-01-01T10:00:00Z"
    assert set(rows[0]) == set(EXPORT_COLUMNS)


def test_column_subset_and_table_export(capsys, tmp_path):
    path = tmp_path / "out.csv"
    export_records(records(), fmt="csv", output=path, columns=("message_id", "sender_name"))
    header = path.read_text(encoding="utf-8").splitlines()[0]
    assert header == "message_id,sender_name"

    export_records(records(), fmt="table", output="-")
    captured = capsys.readouterr().out
    assert "Message Id" in captured
    assert "Alice" in captured


def test_infer_format():
    assert infer_format(Path("a.csv")) == "csv"
    assert infer_format(Path("a.json")) == "json"
    assert infer_format(Path("a.ndjson")) == "jsonl"
    assert infer_format(Path("a.unknown")) == "jsonl"
