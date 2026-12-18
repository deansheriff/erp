"""Agents fixtures (ADR 0041): the HR fixture organisation with Ada as Super
Administrator and the assistant turned on with every data kind; a role that may only
look things up (the agent's), and one that lets Chi give tasks. A fake model plays back
scripted turns and keeps every call; nothing reaches the internet."""

import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.authz import engine
from app.authz.models import Role, RoleAssignment, RoleGrant
from app.core import clock
from app.identity.models import User
from app.identity.schemas import Actor
from app.modules.agents import setup
from app.modules.agents.setup import AgentInput
from app.modules.assistant import providers
from app.modules.assistant import setup as assistant_setup
from app.modules.assistant.models import KINDS
from app.modules.assistant.providers import ToolCall, Turn
from tests.authz.conftest import People, people  # noqa: F401  (re-exported fixtures)
from tests.files.conftest import scanner  # noqa: F401
from tests.hr.conftest import Hr, hr  # noqa: F401
from tests.org.conftest import Org, org  # noqa: F401

MODEL = "claude-opus-5-5"
LOOKUPS = {
    "hr.employee.read": "organization",
    "leave.request.read": "self",
    "expenses.claim.create": "self",
    "finance.customer.read": "organization",
    "finance.supplier.read": "organization",
    "inventory.item.read": "organization",
}


@dataclass
class Brain:
    """A fake model: each call takes the next scripted turn, or answers "Done." once the
    script runs out. Every call is kept."""

    turns: list[Turn] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)
    endless_tool: str | None = None  # call this tool on every turn

    def generate(self, **_: Any) -> Any:
        raise AssertionError("agents only converse")

    def converse(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[Any] | None = None,
        json_reply: bool = False,
        max_tokens: int = 8000,
    ) -> Turn:
        self.calls.append(
            {"system": system, "messages": [dict(m) for m in messages], "tools": tools}
        )
        if self.endless_tool:
            return looks(self.endless_tool, query="")
        if self.turns:
            return self.turns.pop(0)
        return says("Done.")


def says(text: str, *, kind: str = "answer", links: list[dict[str, str]] | None = None) -> Turn:
    body = {"type": kind, "text": text, "links": links or []}
    return Turn(json.dumps(body), (), 900, 120, MODEL)


def looks(tool: str, /, **arguments: Any) -> Turn:
    return Turn(
        None,
        (ToolCall(f"call_{uuid.uuid4().hex[:6]}", tool, arguments),),
        800,
        40,
        MODEL,
        raw=[{"type": "tool_use", "name": tool}],
    )


def make_role(db: Session, name: str, grants: dict[str, str]) -> Role:
    role = Role(name=name, description="test")
    db.add(role)
    db.flush()
    for key, scope in grants.items():
        db.add(RoleGrant(role_id=role.id, permission_key=key, scope=scope))
    db.flush()
    engine.bump_version(db)
    return role


@dataclass
class Ag:
    hr: Hr
    brain: Brain
    agent_id: uuid.UUID
    lookups: Role

    @property
    def db(self) -> Session:
        return self.hr.db

    def actor(self, who: str) -> Actor:
        return self.hr.actor(who)

    def enable(self, kinds: tuple[str, ...] = KINDS) -> None:
        ada = self.actor("Ada")
        assistant_setup.save(
            self.db,
            ada,
            assistant_setup.SettingsInput(
                "anthropic", MODEL, "sk-test-000000000000wxyz", list(kinds), "200", "90"
            ),
        )
        assistant_setup.turn_on(self.db, ada, accepted=True)

    def let_give(self, who: str, extra: dict[str, str] | None = None) -> None:
        role = make_role(
            self.db, f"Gives tasks {who}", {"agents.task.give": "organization", **(extra or {})}
        )
        self.db.add(
            RoleAssignment(
                user_id=self.hr.org.users[who],
                role_id=role.id,
                valid_from=clock.now() - timedelta(minutes=1),
                reason="test",
            )
        )
        self.db.flush()
        engine.bump_version(self.db)


@pytest.fixture()
def ag(hr: Hr) -> Iterator[Ag]:  # noqa: F811
    ada = hr.db.get(User, hr.org.users["Ada"])
    assert ada is not None
    hr.people.give(ada, "super_administrator")
    lookups = make_role(hr.db, "Lookups only", LOOKUPS)
    brain = Brain()
    providers.set_provider(brain)
    try:
        agent_id = setup.save(
            hr.db,
            hr.actor("Ada"),
            None,
            AgentInput("Femi", "Finance agent", "Keep answers short.", str(lookups.id), True),
        )
        a = Ag(hr, brain, agent_id, lookups)
        a.enable()
        a.let_give("Chi", {"finance.customer.read": "organization"})
        yield a
    finally:
        providers.set_provider(None)
