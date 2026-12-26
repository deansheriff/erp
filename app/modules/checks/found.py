"""What a check hands back (ADR 0043), and small helpers for its words."""

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any


@dataclass(frozen=True, slots=True)
class Record:
    type: str
    id: uuid.UUID
    label: str


@dataclass(frozen=True, slots=True)
class Found:
    check: str
    key: str
    signature: str
    subject: str
    reason: str
    record_at: datetime
    records: list[Record]
    amount: Decimal | None = None
    high: bool = False
    facts: tuple[tuple[str, str], ...] = ()
    brief: tuple[str, ...] = ()  # what Explain may send
    involved: frozenset[uuid.UUID] = frozenset()
    owner: uuid.UUID | None = None  # whose to decide: a project's own manager


def signature(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()


def people(*ids: uuid.UUID | None) -> frozenset[uuid.UUID]:
    return frozenset(i for i in ids if i is not None)


def day(value: Any) -> str:
    assert isinstance(value, date)  # noqa: S101
    return f"{value.day} {value:%b %Y}"
