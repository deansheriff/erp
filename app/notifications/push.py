"""Phone notifications through Expo's push service (ADR 0036).

A worker sweeps notifications waiting to be pushed. For each person it sends one push
per signed-in phone that allowed notifications, unless their quiet hours hold it, in
which case it only waits in the inbox. What leaves the system is the notification's
title (who and what) and context, never a message's text.
"""

import logging
import uuid
from collections import defaultdict
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.config import get_settings
from app.core.db import session_scope
from app.identity.models import UserSession
from app.notifications import service
from app.notifications.models import Notification

log = logging.getLogger("app.notifications")

BATCH = 100  # Expo accepts up to 100 messages per request
GIVE_UP_AFTER = timedelta(hours=24)

Sender = Callable[[list[dict[str, Any]]], list[dict[str, Any]]]


def _expo(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    settings = get_settings()
    headers = {"accept": "application/json", "content-type": "application/json"}
    token = settings.expo_access_token.get_secret_value()
    if token:
        headers["authorization"] = f"Bearer {token}"
    response = httpx.post(settings.expo_push_url, json=messages, headers=headers, timeout=15)
    response.raise_for_status()
    tickets: list[dict[str, Any]] = response.json().get("data", [])
    return tickets


_sender: Sender = _expo


def set_sender(sender: Sender | None) -> None:
    """Tests replace the network call; None restores Expo."""
    global _sender  # noqa: PLW0603
    _sender = sender or _expo


def _tokens(db: Session, user_ids: set[uuid.UUID]) -> dict[uuid.UUID, list[UserSession]]:
    now = clock.now()
    out: dict[uuid.UUID, list[UserSession]] = defaultdict(list)
    for s in db.scalars(
        select(UserSession).where(
            UserSession.user_id.in_(user_ids),
            UserSession.kind == "device",
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
            UserSession.push_token.is_not(None),
        )
    ):
        out[s.user_id].append(s)
    return out


def push_pending(limit: int = 200) -> int:
    """Send waiting pushes. Returns how many notifications were pushed."""
    with session_scope() as db:
        return _push(db, limit)


Owner = tuple[Notification, UserSession]


def _plan(db: Session, rows: list[Notification]) -> tuple[list[dict[str, Any]], list[Owner]]:
    """Settle the rows that won't be pushed and build one message per phone for the rest."""
    now = clock.now()
    phones = _tokens(db, {r.user_id for r in rows})
    prefs = {u: service.preferences(db, u) for u in {r.user_id for r in rows}}
    messages: list[dict[str, Any]] = []
    owners: list[Owner] = []
    for row in rows:
        if row.created_at + GIVE_UP_AFTER <= now:
            row.push_state = "failed"
        elif not phones.get(row.user_id):
            row.push_state = "none"
        elif service.in_quiet_hours(prefs[row.user_id], now):
            row.push_state = "held"
        else:
            for phone in phones[row.user_id]:
                messages.append(
                    {
                        "to": phone.push_token,
                        "title": row.title,
                        "body": row.context or "",
                        "sound": "default",
                        "priority": "high",  # delivered at once, even when the phone dozes
                        "channelId": "default",
                        "data": {"id": str(row.id), "link": row.link},
                    }
                )
                owners.append((row, phone))
    return messages, owners


def _send(
    messages: list[dict[str, Any]], owners: list[Owner]
) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    """Send in batches; returns the notifications delivered and those attempted."""
    delivered: set[uuid.UUID] = set()
    attempted: set[uuid.UUID] = set()
    for start in range(0, len(messages), BATCH):
        chunk, chunk_owners = messages[start : start + BATCH], owners[start : start + BATCH]
        try:
            tickets = _sender(chunk)
        except (httpx.HTTPError, ValueError):
            log.warning("push_send_failed", extra={"messages": len(chunk)})
            continue  # these stay pending and are tried again on the next sweep
        for (row, phone), ticket in zip(chunk_owners, tickets, strict=False):
            attempted.add(row.id)
            if ticket.get("status") == "ok":
                delivered.add(row.id)
            elif (ticket.get("details") or {}).get("error") == "DeviceNotRegistered":
                phone.push_token = None  # the app was removed or notifications turned off
    return delivered, attempted


def _push(db: Session, limit: int) -> int:
    rows = list(
        db.scalars(
            select(Notification)
            .where(Notification.push_state == "pending")
            .order_by(Notification.created_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    )
    if not rows:
        return 0
    messages, owners = _plan(db, rows)
    delivered, attempted = _send(messages, owners)
    now = clock.now()
    for row, _ in owners:
        if row.id in delivered:
            row.push_state, row.pushed_at = "sent", now
        elif row.id in attempted:
            row.push_state = "failed"
    return len(delivered)
