from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from telethon.tl.types import Channel, User

from telescrape.filters import FilterError, MessageFilter, normalize_sender
from telescrape.models import MessageRecord
from telescrape.scraper import ScrapeOptions, scrape_chat
from telescrape.db import Store


def make_record(
    message_id: int,
    *,
    text: str = "",
    sender_id: int | None = 111,
    sender_name: str | None = "Alice Smith",
    sender_username: str | None = "alice",
    date: datetime | None = None,
    media_type: str | None = None,
    is_service: bool = False,
    reply_to_msg_id: int | None = None,
) -> MessageRecord:
    return MessageRecord(
        chat_id=-1001234567890,
        chat_title="Test Group",
        chat_username="testgroup",
        chat_type="supergroup",
        message_id=message_id,
        date=date or datetime(2024, 1, message_id, 12, 0, tzinfo=timezone.utc),
        sender_id=sender_id,
        sender_name=sender_name,
        sender_username=sender_username,
        text=text,
        media_type=media_type,
        is_service=is_service,
        reply_to_msg_id=reply_to_msg_id,
    )


def test_keywords_any_all_and_exclude():
    records = [
        make_record(1, text="Hello world"),
        make_record(2, text="hello delay"),
        make_record(3, text="nothing here"),
    ]
    assert [r.message_id for r in records if MessageFilter(keywords=["hello"]).matches(r)] == [1, 2]
    assert [
        r.message_id
        for r in records
        if MessageFilter(keywords=["hello", "world"], keyword_mode="all").matches(r)
    ] == [1]
    assert [
        r.message_id
        for r in records
        if MessageFilter(keywords=["hello"], exclude_keywords=["delay"]).matches(r)
    ] == [1]


def test_keywords_are_literal_unless_regex_enabled():
    record = make_record(1, text="abc")
    assert not MessageFilter(keywords=["a.c"]).matches(record)
    assert MessageFilter(keywords=["a.c"], regex=True).matches(record)
    assert MessageFilter(keywords=["A.C"], regex=True, case_sensitive=True).matches(record) is False
    assert MessageFilter(keywords=["A.C"], regex=True).matches(record) is True


def test_sender_filters_by_id_username_and_name():
    alice = make_record(1, sender_id=111, sender_name="Alice Smith", sender_username="alice")
    bob = make_record(2, sender_id=222, sender_name="Bob Jones", sender_username="bob")
    assert MessageFilter(senders=["111"]).matches(alice)
    assert MessageFilter(senders=["@alice"]).matches(alice)
    assert MessageFilter(senders=["Alice Smith"]).matches(alice)
    assert not MessageFilter(senders=["@alice"]).matches(bob)
    assert MessageFilter(exclude_senders=["@bob"]).matches(alice)
    assert not MessageFilter(exclude_senders=["@bob"]).matches(bob)
    assert MessageFilter(sender_names=["smith"]).matches(alice)
    assert not MessageFilter(sender_names=["smith"]).matches(bob)
    assert normalize_sender("@Alice") == "alice"


def test_date_length_media_service_and_reply_filters():
    early = make_record(1, text="hi", date=datetime(2024, 1, 1, tzinfo=timezone.utc))
    late = make_record(2, text="longer text", date=datetime(2024, 2, 1, tzinfo=timezone.utc))
    photo = make_record(3, media_type="photo", text="pic")
    service = make_record(4, text="Alice joined", is_service=True)
    reply = make_record(5, text="re", reply_to_msg_id=1)

    since = datetime(2024, 1, 15, tzinfo=timezone.utc)
    assert [r.message_id for r in [early, late] if MessageFilter(since=since).matches(r)] == [2]
    assert [r.message_id for r in [early, late] if MessageFilter(min_length=5).matches(r)] == [2]
    assert [r.message_id for r in [early, photo] if MessageFilter(has_media=True).matches(r)] == [3]
    assert [r.message_id for r in [early, photo] if MessageFilter(has_media=False).matches(r)] == [1]
    assert [r.message_id for r in [early, photo] if MessageFilter(media_types={"photo"}).matches(r)] == [3]
    assert not MessageFilter().matches(service)
    assert MessageFilter(include_service=True).matches(service)
    assert [r.message_id for r in [early, reply] if MessageFilter(replies_only=True).matches(r)] == [5]


def test_invalid_filter_configuration():
    with pytest.raises(FilterError):
        MessageFilter(keyword_mode="bogus")
    with pytest.raises(FilterError):
        MessageFilter(keywords=["("], regex=True)
    with pytest.raises(FilterError):
        MessageFilter(min_length=-1)


# ---------------------------------------------------------------------------
# Store + scrape pipeline with a fake Telethon client
# ---------------------------------------------------------------------------


class FakeFile:
    def __init__(self, name: str, size: int, mime_type: str, ext: str):
        self.name = name
        self.size = size
        self.mime_type = mime_type
        self.ext = ext


class FakeMessage:
    def __init__(
        self,
        message_id: int,
        text: str,
        date: datetime,
        sender: User,
        *,
        photo: bool = False,
        service: bool = False,
        reply_to_msg_id: int | None = None,
    ):
        self.id = message_id
        self.message = text
        self.text = text
        self.date = date
        self.sender = sender
        self.sender_id = sender.id
        self.photo = object() if photo else None
        self.action = object() if service else None
        self.reply_to_msg_id = reply_to_msg_id
        self.reply_to = None
        self.forward = None
        self.views = 10
        self.forwards = 1
        self.grouped_id = None
        self.via_bot_id = None
        self.out = False
        self.file = FakeFile("photo.jpg", 1234, "image/jpeg", ".jpg") if photo else None

    async def download_media(self, file: str) -> str:
        Path(file).write_bytes(b"fake image bytes")
        return file


class FakeClient:
    def __init__(self, entity, messages):
        self.entity = entity
        self.messages = messages
        self.scan_kwargs = None

    async def get_entity(self, target):
        return self.entity

    async def iter_messages(self, entity, **kwargs):
        self.scan_kwargs = kwargs
        messages = sorted(self.messages, key=lambda message: message.id)
        if not kwargs.get("reverse"):
            messages = list(reversed(messages))
        limit = kwargs.get("limit")
        count = 0
        for message in messages:
            if limit is not None and count >= limit:
                break
            count += 1
            yield message


def fake_entity() -> Channel:
    return Channel(
        id=1234567890,
        title="Test Group",
        photo=None,
        date=datetime(2024, 1, 1, tzinfo=timezone.utc),
        megagroup=True,
        access_hash=0,
        username="testgroup",
        participants_count=42,
    )


def fake_messages() -> list[FakeMessage]:
    alice = User(id=111, first_name="Alice", last_name="Smith", username="alice", access_hash=0)
    bob = User(id=222, first_name="Bob", last_name="Jones", username="bob", access_hash=0)
    return [
        FakeMessage(1, "Hello world", datetime(2024, 1, 1, 10, tzinfo=timezone.utc), alice),
        FakeMessage(2, "BUY NOW crypto", datetime(2024, 1, 2, 10, tzinfo=timezone.utc), bob),
        FakeMessage(
            3,
            "Hello again with photo",
            datetime(2024, 1, 3, 10, tzinfo=timezone.utc),
            alice,
            photo=True,
        ),
        FakeMessage(
            4,
            "",
            datetime(2024, 1, 4, 10, tzinfo=timezone.utc),
            alice,
            service=True,
        ),
        FakeMessage(
            5,
            "A reply message",
            datetime(2024, 1, 5, 10, tzinfo=timezone.utc),
            bob,
            reply_to_msg_id=1,
        ),
    ]


@pytest.mark.asyncio
async def test_scrape_filters_stores_and_downloads_media(tmp_path):
    db_path = tmp_path / "messages.db"
    media_dir = tmp_path / "media"
    client = FakeClient(fake_entity(), fake_messages())
    with Store(db_path) as store:
        result = await scrape_chat(
            client,
            "@testgroup",
            MessageFilter(keywords=["hello"]),
            store,
            ScrapeOptions(media_dir=media_dir),
        )
        assert result.scanned == 5
        assert result.matched == 2
        assert result.saved == 2
        assert store.count_records() == 2
        stored = list(store.iter_records(run_id=result.run_id))
        assert [record.message_id for record in stored] == [1, 3]
        photo = stored[1]
        assert photo.media_path is not None
        assert Path(photo.media_path).read_bytes() == b"fake image bytes"
        assert photo.chat_id == -1001234567890
        assert photo.sender_name == "Alice Smith"
        assert store.list_chats()[0]["message_count"] == 2


@pytest.mark.asyncio
async def test_scrape_upsert_is_idempotent_and_tags_runs(tmp_path):
    db_path = tmp_path / "messages.db"
    client = FakeClient(fake_entity(), fake_messages())
    with Store(db_path) as store:
        first = await scrape_chat(
            client, "@testgroup", MessageFilter(), store, ScrapeOptions()
        )
        assert first.matched == 4  # service message ignored by default
        assert store.count_records() == 4
        assert len(list(store.iter_records(run_id=first.run_id))) == 4

        second = await scrape_chat(
            client, "@testgroup", MessageFilter(include_service=True), store, ScrapeOptions()
        )
        assert second.matched == 5
        assert store.count_records() == 5
        assert len(list(store.iter_records(run_id=second.run_id))) == 5


@pytest.mark.asyncio
async def test_scrape_limit_and_date_break(tmp_path):
    db_path = tmp_path / "messages.db"
    client = FakeClient(fake_entity(), fake_messages())
    with Store(db_path) as store:
        result = await scrape_chat(
            client,
            "@testgroup",
            MessageFilter(),
            store,
            ScrapeOptions(limit=3),
        )
        assert result.scanned == 3
        assert result.matched == 2

    client = FakeClient(fake_entity(), fake_messages())
    with Store(db_path) as store:
        result = await scrape_chat(
            client,
            "@testgroup",
            MessageFilter(since=datetime(2024, 1, 4, tzinfo=timezone.utc)),
            store,
            ScrapeOptions(),
        )
        # Newest-first iteration scans 5 and 4, then stops at message 3 (< since).
        assert result.scanned == 3
        assert [record.message_id for record in store.iter_records(run_id=result.run_id)] == [5]
