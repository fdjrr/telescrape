from __future__ import annotations

import csv
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from telescrape.db import Store
from telescrape.models import ChatInfo, MessageRecord


def seed_database(path: Path) -> None:
    with Store(path) as store:
        store.upsert_chat(
            ChatInfo(
                chat_id=-1001234567890,
                title="Grup Uji",
                username="grupuji",
                chat_type="supergroup",
            )
        )
        store.upsert_chat(
            ChatInfo(chat_id=555, title="Alice", username="alice", chat_type="private")
        )
        store.upsert_messages(
            [
                MessageRecord(
                    chat_id=-1001234567890,
                    chat_title="Grup Uji",
                    chat_username="grupuji",
                    chat_type="supergroup",
                    message_id=1,
                    date=datetime(2024, 1, 1, 10, tzinfo=timezone.utc),
                    sender_id=111,
                    sender_name="Alice",
                    sender_username="alice",
                    text="Hello world",
                ),
                MessageRecord(
                    chat_id=-1001234567890,
                    chat_title="Grup Uji",
                    chat_username="grupuji",
                    chat_type="supergroup",
                    message_id=2,
                    date=datetime(2024, 1, 2, 10, tzinfo=timezone.utc),
                    sender_id=222,
                    sender_name="Bob",
                    sender_username="bob",
                    text="BUY NOW crypto",
                ),
                MessageRecord(
                    chat_id=-1001234567890,
                    chat_title="Grup Uji",
                    chat_username="grupuji",
                    chat_type="supergroup",
                    message_id=3,
                    date=datetime(2024, 1, 3, 10, tzinfo=timezone.utc),
                    sender_id=111,
                    sender_name="Alice",
                    sender_username="alice",
                    text="Hello again",
                    media_type="photo",
                ),
                MessageRecord(
                    chat_id=555,
                    chat_title="Alice",
                    chat_username="alice",
                    chat_type="private",
                    message_id=10,
                    date=datetime(2024, 1, 4, 10, tzinfo=timezone.utc),
                    sender_id=111,
                    sender_name="Alice",
                    sender_username="alice",
                    text="Hello in private",
                ),
            ],
            run_id=1,
        )


def run_cli(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "telescrape", *args],
        cwd=cwd,
        text=True,
        capture_output=True,
        check=False,
    )


def test_cli_help():
    result = subprocess.run(
        [sys.executable, "-m", "telescrape", "--help"],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0
    assert "scrape" in result.stdout
    assert "query" in result.stdout


def test_query_keyword_to_csv_stdout(tmp_path):
    seed_database(tmp_path / "data.db")
    result = run_cli(
        "query",
        "--db",
        "data.db",
        "--keyword",
        "hello",
        "--output",
        "-",
        "--format",
        "csv",
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr
    rows = list(csv.DictReader(result.stdout.splitlines()))
    assert [row["message_id"] for row in rows] == ["1", "3", "10"]
    assert "3 message(s)" in result.stderr


def test_query_sender_and_chat_filters_to_json(tmp_path):
    seed_database(tmp_path / "data.db")
    result = run_cli(
        "query",
        "grupuji",
        "--db",
        "data.db",
        "--sender",
        "@alice",
        "--format",
        "json",
        "--output",
        "filtered.json",
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads((tmp_path / "filtered.json").read_text(encoding="utf-8"))
    assert [item["message_id"] for item in payload] == [1, 3]
    assert all(item["chat_username"] == "grupuji" for item in payload)


def test_query_media_and_date_filters(tmp_path):
    seed_database(tmp_path / "data.db")
    result = run_cli(
        "query",
        "--db",
        "data.db",
        "--media",
        "--since",
        "2024-01-02",
        "--format",
        "jsonl",
        "--output",
        "-",
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    assert [row["message_id"] for row in rows] == [3]


def test_stats(tmp_path):
    seed_database(tmp_path / "data.db")
    result = run_cli("stats", "--db", "data.db", "--json", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["total"] == 4
    assert payload["chats"][0]["messages"] == 3


def test_query_missing_database_is_clear(tmp_path):
    result = run_cli("query", "--db", "missing.db", cwd=tmp_path)
    assert result.returncode == 1
    assert "database not found" in result.stderr
