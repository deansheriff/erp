"""Agents through the browser (Phase 18a): the Super Administrator turns the assistant
on, makes an agent with a lookup role, gives it a task, and reads the timeline as the
task runs; the settings save limits; other people can't open the pages."""

import html
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.db import session_scope
from app.modules.agents import run
from app.modules.agents.models import Agent, AgentTask
from app.modules.assistant import providers
from tests.agents.conftest import LOOKUPS, Brain, looks, make_role, says
from tests.conftest import csrf_token
from tests.web.test_finance_screens import admin  # noqa: F401  (fixture)
from tests.web.test_hr_screens import _add_and_invite

pytestmark = pytest.mark.db
KEY = "sk-test-0000000000000000wxyz"


@pytest.fixture()
def brain() -> Iterator[Brain]:
    fake = Brain()
    providers.set_provider(fake)
    try:
        yield fake
    finally:
        providers.set_provider(None)


def _post(client: TestClient, url: str, data: dict[str, Any] | None = None) -> Any:
    return client.post(url, data={**(data or {}), "csrf_token": csrf_token(client)})


def _turn_on(admin: TestClient) -> None:  # noqa: F811
    admin.post(
        "/assistant/settings/save",
        data={
            "provider": "anthropic",
            "model": "claude-opus-5-5",
            "api_key": KEY,
            "kind": ["directory", "personal_details"],
            "monthly_cap": "200",
            "history_days": "90",
            "csrf_token": csrf_token(admin),
        },
    )
    assert "The assistant is on." in _post(admin, "/assistant/settings/on", {"accept": "1"}).text


def _role() -> str:
    with session_scope() as db:
        return str(make_role(db, "Agent lookups", LOOKUPS).id)


def test_an_agent_answers_a_task(admin: TestClient, brain: Brain) -> None:  # noqa: F811
    page = admin.get("/agents/tasks")
    assert page.status_code == 200 and "The AI assistant is off." in page.text
    _turn_on(admin)
    assert "No agents yet" in admin.get("/agents/tasks").text
    page = html.unescape(admin.get("/agents/settings").text)
    assert "New agent" in page and "Tasks per person each month" in page
    r = _post(
        admin, "/agents/settings/agents", {"name": "Ada", "job": "HR agent", "is_active": "on"}
    )
    assert r.status_code == 422 and "Choose a role before turning it on." in html.unescape(r.text)
    role = _role()
    r = _post(
        admin,
        "/agents/settings/agents",
        {
            "name": "Ada",
            "job": "HR agent",
            "role_id": role,
            "instructions": "Be brief.",
            "is_active": "on",
        },
    )
    assert r.status_code == 200 and "Agent saved." in r.text
    with session_scope() as db:
        agent_id = str(db.scalars(select(Agent.id)).one())

    page = html.unescape(admin.get("/agents/tasks").text)
    assert "Ada — HR agent" in page and "Can look up: People" in page
    r = _post(admin, "/agents/tasks", {"agent_id": agent_id, "request": ""})
    assert r.status_code == 422 and "Say what you need." in r.text
    brain.turns = [looks("find_people", query="Amaka"), says("Which Amaka?", kind="question")]
    r = _post(admin, "/agents/tasks", {"agent_id": agent_id, "request": "Find Amaka's email"})
    assert r.status_code == 200
    page = html.unescape(r.text)
    assert "Find Amaka's email" in page and 'hx-trigger="every 3s"' in page  # it polls
    with session_scope() as db:
        task_id = db.scalars(select(AgentTask.id)).one()
        run.settle(db, task_id)
    timeline = html.unescape(admin.get(f"/agents/tasks/{task_id}/timeline").text)
    assert "Searched the directory for “Amaka”" in timeline
    assert "Which Amaka?" in timeline and 'name="reply"' in timeline
    assert "every 3s" not in timeline  # it stops polling while it waits
    brain.turns = [says("Amaka works in Sales.\n\n| Name | Team |\n|---|---|\n| Amaka | Sales |")]
    r = _post(admin, f"/agents/tasks/{task_id}/reply", {"reply": "Amaka Okafor"})
    assert r.status_code == 200
    with session_scope() as db:
        run.settle(db, task_id)
    page = html.unescape(admin.get(f"/agents/tasks/{task_id}").text)
    assert "<table>" in page and "Add more to this task" in page and "Done" in page
    assert "<script" not in page.split("Amaka works in Sales")[1][:400]

    r = _post(admin, "/agents/settings/limits", {"task_cap": "0", "step_cap": "25"})
    assert r.status_code == 422 and "from 1 to 10,000" in html.unescape(r.text)
    r = _post(admin, "/agents/settings/limits", {"task_cap": "50", "step_cap": "10"})
    assert r.status_code == 200 and "Limits saved." in r.text
    assert "Usage this month" in r.text


def test_other_people_cant_open_agents(admin: TestClient) -> None:  # noqa: F811
    _, amaka = _add_and_invite(admin)
    assert amaka.get("/agents/tasks").status_code == 403
    assert amaka.get("/agents/settings").status_code == 403
    assert 'href="/agents/tasks"' not in amaka.get("/").text
