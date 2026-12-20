"""Chat bot settings (ADR 0038, stage 16a): the switch; the Chatwoot connection, whose
token and secret are encrypted and never shown again; the Chatwoot inboxes, each
answering for a list of restaurant branches, each with an optional transfer account and
Chatwoot team (ADR 0039); and the handoff
rules, limits and messages. Every change is audited, never with a secret."""

import re
import uuid
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.secrets import decrypt, encrypt
from app.identity.schemas import Actor
from app.modules.chatbot import chatwoot, common
from app.modules.chatbot.models import CATEGORIES, SWITCH, ChatbotInbox, ChatbotInboxBranch
from app.modules.finance import service as finance
from app.modules.pos import service as pos

MAX_KEYWORDS = 60
MAX_MESSAGE = 1000

# ------------------------------------------------------------------ the switch


def set_switch(db: Session, actor: Actor, value: str) -> None:
    """On needs the connection, an inbox and the AI acceptance. Paused and off always work."""
    common.require(db, actor, common.SWITCH)
    if value not in SWITCH:
        raise ValidationFailed(field_errors={"switch": "Choose on, paused or off."})
    row = common.settings(db)
    if value == "on":
        ready = common.readiness(db)
        if not ready.connected:
            raise Conflict("Connect Chatwoot before turning the bot on.")
        if not ready.inboxes:
            raise Conflict("Link a Chatwoot inbox to a branch before turning the bot on.")
        if not ready.pos_bot:
            raise Conflict("Set up the Restaurant bot in POS Setup before turning the bot on.")
        problem = common.ai_problem(db)
        if problem:
            raise Conflict(problem)
    before, row.switch = row.switch, value
    db.flush()
    common.audit(db, actor, "switch", "chatbot_settings", 1, before=before, after=value)


# ------------------------------------------------------------------ the connection


@dataclass(frozen=True, slots=True)
class ConnectionInput:
    url: str
    public_url: str  # blank: the same as url
    account_id: str
    bot_token: str  # blank keeps the saved one
    webhook_secret: str  # blank keeps the saved one


def _url(value: str, key: str, errors: dict[str, str]) -> str:
    url = value.strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment:
        errors[key] = "Enter the address, starting with https://"
    elif len(url) > 300:
        errors[key] = "Keep it to 300 characters."
    return url


def _secret(value: str, key: str, errors: dict[str, str]) -> str:
    secret = value.strip()
    if secret and (len(secret) < 8 or len(secret) > 500 or any(c.isspace() for c in secret)):
        errors[key] = "That doesn't look right. Copy it again from Chatwoot."
    return secret


def save_connection(db: Session, actor: Actor, data: ConnectionInput) -> None:
    common.require(db, actor, common.SETTINGS)
    row = common.settings(db)
    errors: dict[str, str] = {}
    url = _url(data.url, "url", errors)
    public = _url(data.public_url, "public_url", errors) if data.public_url.strip() else url
    local = urlsplit(public).hostname in ("localhost", "127.0.0.1")
    if public and "public_url" not in errors and not public.startswith("https://") and not local:
        errors["public_url"] = "Chatwoot's browser address must use https://"
    account = data.account_id.strip()
    if not account.isdigit() or not 1 <= int(account) <= 10_000_000:
        errors["account_id"] = "Enter Chatwoot's account number."
    token = _secret(data.bot_token, "bot_token", errors)
    secret = _secret(data.webhook_secret, "webhook_secret", errors)
    if not token and not row.bot_token_encrypted:
        errors["bot_token"] = "Paste the agent bot's access token."  # noqa: S105
    if not secret and not row.webhook_secret_encrypted:
        errors["webhook_secret"] = "Paste the agent bot's webhook secret."  # noqa: S105
    if errors:
        raise ValidationFailed(field_errors=errors)
    row.chatwoot_url, row.chatwoot_public_url = url, public
    row.chatwoot_account_id = int(account)
    if token:
        row.bot_token_encrypted, row.bot_token_hint = encrypt(token), token[-4:]
    if secret:
        row.webhook_secret_encrypted, row.webhook_secret_hint = encrypt(secret), secret[-4:]
    db.flush()
    common.audit(
        db,
        actor,
        "connection.update",
        "chatbot_settings",
        1,
        url=url,
        public_url=public,
        account_id=int(account),
        bot_token_changed=bool(token),
        webhook_secret_changed=bool(secret),
    )


def test_connection(db: Session, actor: Actor) -> chatwoot.ConnectionCheck:
    common.require(db, actor, common.SETTINGS)
    row = common.settings(db)
    if not (row.chatwoot_url and row.chatwoot_account_id and row.bot_token_encrypted):
        raise Conflict("Save the Chatwoot address, account and bot token first.")
    result = chatwoot.check_connection(
        row.chatwoot_url, row.chatwoot_account_id, decrypt(row.bot_token_encrypted)
    )
    common.audit(
        db,
        actor,
        "connection.test",
        "chatbot_settings",
        1,
        reachable=result.reachable,
        token_ok=result.token_ok,
    )
    return result


# ------------------------------------------------------------------ inboxes

MAX_INBOX_BRANCHES = 20


@dataclass(frozen=True, slots=True)
class BranchInput:
    branch_id: str  # blank rows are ignored
    transfer_account_id: str = ""  # blank: pay on collection only
    team_id: str = ""  # blank: handoffs stay unassigned


@dataclass(frozen=True, slots=True)
class InboxInput:
    inbox_id: str
    name: str
    branches: tuple[BranchInput, ...]  # in the order the bot lists them


@dataclass(frozen=True, slots=True)
class InboxBranchRow:
    branch_id: uuid.UUID
    branch: str
    transfer_account_id: uuid.UUID | None
    transfer: str | None  # the account's label, or None for collection only
    team_id: int | None


@dataclass(frozen=True, slots=True)
class InboxRow:
    id: uuid.UUID
    inbox_id: int
    name: str
    branches: list[InboxBranchRow]

    @property
    def asks(self) -> bool:
        """With several branches the bot asks the customer which one."""
        return len(self.branches) > 1


def _uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value.strip())
    except (ValueError, AttributeError):
        return None


def inboxes(db: Session) -> list[InboxRow]:
    branches = {b.id: b.name for b in pos.restaurant_branches(db)}
    accounts = {a.id: a.label for a in finance.transfer_accounts(db)}
    links: dict[uuid.UUID, list[InboxBranchRow]] = {}
    for link in db.scalars(
        select(ChatbotInboxBranch).order_by(
            ChatbotInboxBranch.chatbot_inbox_id, ChatbotInboxBranch.position
        )
    ):
        links.setdefault(link.chatbot_inbox_id, []).append(
            InboxBranchRow(
                link.branch_id,
                branches.get(link.branch_id, "A branch that's no longer a restaurant"),
                link.transfer_account_id,
                accounts.get(link.transfer_account_id) if link.transfer_account_id else None,
                link.team_id,
            )
        )
    rows = db.scalars(select(ChatbotInbox).order_by(ChatbotInbox.inbox_id))
    return [InboxRow(r.id, r.inbox_id, r.name, links.get(r.id, [])) for r in rows]


def _branch_rows(
    db: Session, rows: tuple[BranchInput, ...], errors: dict[str, str]
) -> list[tuple[uuid.UUID, uuid.UUID | None, int | None]]:
    """Check the branch rows (blank ones are skipped). Errors are keyed by row number."""
    out: list[tuple[uuid.UUID, uuid.UUID | None, int | None]] = []
    seen: set[uuid.UUID] = set()
    for n, row in enumerate(rows):
        if not row.branch_id.strip():
            if row.transfer_account_id.strip() or row.team_id.strip():
                errors[f"branch_id_{n}"] = "Choose the branch, or clear this row."
            continue
        branch_id = _uuid(row.branch_id)
        if branch_id is None or pos.restaurant_branch(db, branch_id) is None:
            errors[f"branch_id_{n}"] = "Choose a restaurant branch."
            continue
        if branch_id in seen:
            errors[f"branch_id_{n}"] = "This branch is already in the list."
            continue
        seen.add(branch_id)
        account = row.transfer_account_id.strip()
        account_id = _uuid(account) if account else None
        if account and (account_id is None or finance.transfer_account(db, account_id) is None):
            errors[f"transfer_account_id_{n}"] = "Choose one of Finance's bank accounts, or none."
        team = row.team_id.strip()
        if team and (not team.isdigit() or not 1 <= int(team) <= 10_000_000):
            errors[f"team_id_{n}"] = "Enter the team's number from Chatwoot, or leave it empty."
        out.append((branch_id, account_id, int(team) if team.isdigit() else None))
    if not out and not any(k.startswith("branch_id_") for k in errors):
        errors["branches"] = "Add at least one branch."
    elif len(out) > MAX_INBOX_BRANCHES:
        errors["branches"] = f"An inbox can answer for up to {MAX_INBOX_BRANCHES} branches."
    return out


def save_inbox(db: Session, actor: Actor, row_id: uuid.UUID | None, data: InboxInput) -> uuid.UUID:
    """Link a Chatwoot inbox to the branches it answers for, or change a link."""
    common.require(db, actor, common.SETTINGS)
    errors: dict[str, str] = {}
    number = data.inbox_id.strip()
    if not number.isdigit() or not 1 <= int(number) <= 10_000_000:
        errors["inbox_id"] = "Enter the inbox's number from Chatwoot."
    name = " ".join(data.name.split())
    if not name:
        errors["inbox_name"] = "Name the inbox, as Chatwoot does."
    elif len(name) > 120:
        errors["inbox_name"] = "Keep it to 120 characters."
    branches = _branch_rows(db, data.branches, errors)
    taken = (
        db.scalars(select(ChatbotInbox.id).where(ChatbotInbox.inbox_id == int(number))).first()
        if "inbox_id" not in errors
        else None
    )
    if taken is not None and taken != row_id:
        errors["inbox_id"] = "That inbox is already linked."
    if errors:
        raise ValidationFailed(field_errors=errors)
    if row_id is None:
        row = ChatbotInbox(inbox_id=int(number), name=name)
        db.add(row)
    else:
        found = db.get(ChatbotInbox, row_id)
        if found is None:
            raise NotFound()
        row = found
        row.inbox_id, row.name = int(number), name
        db.execute(delete(ChatbotInboxBranch).where(ChatbotInboxBranch.chatbot_inbox_id == row.id))
    db.flush()
    for position, (branch_id, account_id, team_id) in enumerate(branches):
        db.add(
            ChatbotInboxBranch(
                chatbot_inbox_id=row.id,
                position=position,
                branch_id=branch_id,
                transfer_account_id=account_id,
                team_id=team_id,
            )
        )
    db.flush()
    common.audit(
        db,
        actor,
        "inbox.save",
        "chatbot_inbox",
        row.id,
        inbox_id=row.inbox_id,
        name=name,
        branches=[
            {
                "branch_id": str(b),
                "transfer_account_id": str(a) if a else None,
                "team_id": t,
            }
            for b, a, t in branches
        ],
    )
    return row.id


def remove_inbox(db: Session, actor: Actor, row_id: uuid.UUID) -> None:
    common.require(db, actor, common.SETTINGS)
    row = db.get(ChatbotInbox, row_id)
    if row is None:
        raise NotFound()
    common.audit(db, actor, "inbox.remove", "chatbot_inbox", row.id, inbox_id=row.inbox_id)
    db.delete(row)
    db.flush()


# ------------------------------------------------------------------ rules and messages


@dataclass(frozen=True, slots=True)
class RulesInput:
    keywords: dict[str, str]  # category -> comma-separated keywords
    phrases: str  # comma-separated
    max_turns: str
    confidence: str
    daily_cap: str
    keep_days: str
    greeting: str
    holding_message: str
    accepted_message: str
    rejected_message: str


def split_words(text: str) -> list[str]:
    """Comma-separated words, lower case, de-duplicated in order."""
    out: list[str] = []
    for part in text.split(","):
        word = " ".join(part.split()).lower()[:60]
        if word and word not in out:
            out.append(word)
    return out


def _int(text: str, key: str, low: int, high: int, errors: dict[str, str]) -> int:
    try:
        value = int(text.strip())
    except ValueError:
        value = low - 1
    if not low <= value <= high:
        errors[key] = f"Enter a whole number from {low} to {high:,}."
    return value


def _decimal(text: str, key: str, low: Decimal, high: Decimal, errors: dict[str, str]) -> Decimal:
    try:
        value = Decimal(text.strip().replace(",", ""))
    except InvalidOperation:
        value = low - 1
    if not value.is_finite() or not low <= value <= high:
        errors[key] = f"Enter a number from {low} to {high:,}."
        return low
    return value


_PLACEHOLDER = re.compile(r"\{([a-z_]*)\}")


def _message(text: str, key: str, allowed: set[str], errors: dict[str, str]) -> str:
    message = text.strip()
    if not message:
        errors[key] = "Write the message."
    elif len(message) > MAX_MESSAGE:
        errors[key] = f"Keep it to {MAX_MESSAGE:,} characters."
    else:
        unknown = {p for p in _PLACEHOLDER.findall(message) if p not in allowed}
        if unknown:
            known = " ".join("{" + a + "}" for a in sorted(allowed)) or "none"
            errors[key] = f"Only these placeholders work here: {known}."
    return message


def save_rules(db: Session, actor: Actor, data: RulesInput) -> None:
    common.require(db, actor, common.SETTINGS)
    errors: dict[str, str] = {}
    keywords = {c: split_words(data.keywords.get(c, "")) for c in CATEGORIES}
    for category, words in keywords.items():
        if not words:
            errors[f"kw_{category}"] = "Keep at least one word."
        elif len(words) > MAX_KEYWORDS:
            errors[f"kw_{category}"] = f"Keep it to {MAX_KEYWORDS} words."
    phrases = split_words(data.phrases)
    if not phrases:
        errors["phrases"] = "Keep at least one phrase."
    elif len(phrases) > MAX_KEYWORDS:
        errors["phrases"] = f"Keep it to {MAX_KEYWORDS} phrases."
    turns = _int(data.max_turns, "max_turns", 1, 50, errors)
    confidence = _decimal(data.confidence, "confidence", Decimal("0"), Decimal("1"), errors)
    cap = _decimal(data.daily_cap, "daily_cap", Decimal("0"), Decimal("10000"), errors)
    days = _int(data.keep_days, "keep_days", 1, 3650, errors)
    greeting = _message(data.greeting, "greeting", set(), errors)
    holding = _message(data.holding_message, "holding_message", set(), errors)
    accepted = _message(data.accepted_message, "accepted_message", {"number"}, errors)
    rejected = _message(data.rejected_message, "rejected_message", {"number", "reason"}, errors)
    if errors:
        raise ValidationFailed(field_errors=errors)
    row = common.settings(db)
    row.handoff_keywords, row.human_phrases = keywords, phrases
    row.max_turns, row.confidence = turns, confidence.quantize(Decimal("0.01"))
    row.daily_cap_usd, row.keep_days = cap.quantize(Decimal("0.01")), days
    row.greeting, row.holding_message = greeting, holding
    row.accepted_message, row.rejected_message = accepted, rejected
    db.flush()
    common.audit(
        db,
        actor,
        "rules.update",
        "chatbot_settings",
        1,
        keywords=keywords,
        phrases=phrases,
        max_turns=turns,
        confidence=str(row.confidence),
        daily_cap_usd=str(row.daily_cap_usd),
        keep_days=days,
    )
