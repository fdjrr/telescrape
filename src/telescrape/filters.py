"""Client-side message filtering."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable

from .models import MessageRecord


class FilterError(ValueError):
    """Raised for invalid filter configuration."""


def normalize_sender(value: str) -> str:
    return value.strip().lstrip("@").casefold()


@dataclass(slots=True)
class MessageFilter:
    """All filters are combined with logical AND.

    ``keywords`` defaults to "any" (at least one term must match) while
    ``exclude_keywords`` rejects a message when any term matches.
    """

    keywords: list[str] = field(default_factory=list)
    keyword_mode: str = "any"
    regex: bool = False
    case_sensitive: bool = False
    exclude_keywords: list[str] = field(default_factory=list)
    senders: list[str] = field(default_factory=list)
    sender_names: list[str] = field(default_factory=list)
    exclude_senders: list[str] = field(default_factory=list)
    since: datetime | None = None
    until: datetime | None = None
    has_media: bool | None = None
    media_types: set[str] | None = None
    min_length: int | None = None
    max_length: int | None = None
    include_service: bool = False
    replies_only: bool = False
    _senders: set[str] = field(default_factory=set, init=False, repr=False)
    _exclude_senders: set[str] = field(default_factory=set, init=False, repr=False)
    _include_patterns: list[re.Pattern[str]] = field(default_factory=list, init=False, repr=False)
    _exclude_patterns: list[re.Pattern[str]] = field(default_factory=list, init=False, repr=False)

    def __post_init__(self) -> None:
        self.keyword_mode = (self.keyword_mode or "any").lower()
        if self.keyword_mode not in {"any", "all"}:
            raise FilterError("keyword mode must be 'any' or 'all'")
        if self.min_length is not None and self.min_length < 0:
            raise FilterError("min length cannot be negative")
        if self.max_length is not None and self.max_length < 0:
            raise FilterError("max length cannot be negative")
        if self.since and self.until and self.since > self.until:
            raise FilterError("--since must be earlier than --until")
        if self.media_types:
            self.media_types = {item.strip().casefold() for item in self.media_types if item.strip()}

        self._senders = _normalized_set(self.senders)
        self._exclude_senders = _normalized_set(self.exclude_senders)

        flags = 0 if self.case_sensitive else re.IGNORECASE
        try:
            self._include_patterns = self._compile(self.keywords, flags)
            self._exclude_patterns = self._compile(self.exclude_keywords, flags)
        except re.error as exc:
            raise FilterError(f"invalid regular expression: {exc}") from exc

    def _compile(self, terms: Iterable[str], flags: int) -> list[re.Pattern[str]]:
        patterns = []
        for term in terms:
            if not term:
                continue
            expression = term if self.regex else re.escape(term)
            patterns.append(re.compile(expression, flags))
        return patterns

    def _contains(self, text: str, patterns: list[re.Pattern[str]]) -> bool:
        return any(pattern.search(text) for pattern in patterns)

    def _sender_matches(self, record: MessageRecord, values: set[str]) -> bool:
        if not values:
            return False
        candidates = {
            str(record.sender_id) if record.sender_id is not None else "",
            normalize_sender(record.sender_username or ""),
            normalize_sender(record.sender_name or ""),
        }
        candidates.discard("")
        return bool(candidates & values)

    def matches(self, record: MessageRecord) -> bool:
        if record.is_service and not self.include_service:
            return False

        if self.since is not None and record.date < self.since:
            return False
        if self.until is not None and record.date > self.until:
            return False

        text = record.text or ""
        haystack = text if self.case_sensitive else text.casefold()

        if self._include_patterns:
            hits = [bool(pattern.search(haystack)) for pattern in self._include_patterns]
            if self.keyword_mode == "all" and not all(hits):
                return False
            if self.keyword_mode == "any" and not any(hits):
                return False
        if self._exclude_patterns and self._contains(haystack, self._exclude_patterns):
            return False

        if self.senders and not self._sender_matches(record, self._senders):
            return False
        if self._exclude_senders and self._sender_matches(record, self._exclude_senders):
            return False

        if self.sender_names:
            name = (record.sender_name or "").casefold()
            if not all(term.casefold() in name for term in self.sender_names):
                return False

        if self.has_media is True and not record.media_type:
            return False
        if self.has_media is False and record.media_type:
            return False
        if self.media_types and (record.media_type or "").casefold() not in self.media_types:
            return False

        if self.min_length is not None and len(text) < self.min_length:
            return False
        if self.max_length is not None and len(text) > self.max_length:
            return False

        if self.replies_only and record.reply_to_msg_id is None:
            return False

        return True


def _normalized_set(values: Iterable[str]) -> set[str]:
    return {normalize_sender(value) for value in values if value and value.strip()}


def apply_filter(records: Iterable[MessageRecord], message_filter: MessageFilter) -> list[MessageRecord]:
    return [record for record in records if message_filter.matches(record)]
