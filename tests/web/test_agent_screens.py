"""Agents through the browser (Phase 18a): the Super Administrator turns the assistant
on, makes an agent with a lookup role, gives it a task, and reads the timeline as the
task runs; the settings save limits; other people can't open the pages."""

import html
import uuid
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
from tests.files.conftest import scanner  # noqa: F401  (fixture)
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


def _turn_on(
    admin: TestClient,  # noqa: F811
    kinds: tuple[str, ...] = ("directory", "personal_details"),
) -> None:
    admin.post(
        "/assistant/settings/save",
        data={
            "provider": "anthropic",
            "model": "claude-opus-5-5",
            "api_key": KEY,
            "kind": list(kinds),
            "monthly_cap": "200",
            "history_days": "90",
            "csrf_token": csrf_token(admin),
        },
    )
    assert "The assistant is on." in _post(admin, "/assistant/settings/on", {"accept": "1"}).text


def _give(client: TestClient, data: dict[str, str]) -> Any:
    """The task form posts as multipart (it can carry files), with the CSRF header."""
    return client.post(
        "/agents/tasks",
        data=data,
        files=[("files", ("", b"", "application/octet-stream"))],
        headers={"X-CSRF-Token": csrf_token(client)},
    )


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
    assert "Ada — HR agent" in page and "Can work on: People" in page
    r = _give(admin, {"agent_id": agent_id, "request": ""})
    assert r.status_code == 422 and "Say what you need." in r.text
    brain.turns = [looks("find_people", query="Amaka"), says("Which Amaka?", kind="question")]
    r = _give(admin, {"agent_id": agent_id, "request": "Find Amaka's email"})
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


def test_drafts_are_confirmed_on_the_task_page(admin: TestClient, brain: Brain) -> None:  # noqa: F811
    from app.modules.agents.models import AgentDraft
    from app.modules.hr.models import Employee
    from tests.agents.test_drafts import HR_AGENT

    _turn_on(admin, ("directory", "personal_details", "business_records"))
    with session_scope() as db:
        role = str(make_role(db, "HR drafts", HR_AGENT).id)
    _post(
        admin,
        "/agents/settings/agents",
        {"name": "Ada", "job": "HR agent", "role_id": role, "is_active": "on"},
    )
    with session_scope() as db:
        agent_id = str(db.scalars(select(Agent.id)).one())
    brain.turns = [
        looks(
            "draft_new_employee",
            first_name="Ngozi",
            last_name="Okafor",
            phone="0803 123 4567",
            employment_type="Permanent",
            suggested=["employment_type"],
        ),
        looks("draft_requisition", reason="Lekki is busy.", title="Sales Executive"),
        looks("draft_requisition", reason="Spare.", title="Not needed"),
        says("Three drafts for you."),
    ]
    _give(admin, {"agent_id": agent_id, "request": "Add Ngozi and raise two requisitions"})
    with session_scope() as db:
        task_id = db.scalars(select(AgentTask.id)).one()
        run.settle(db, task_id)
        drafts = {d.position: str(d.id) for d in db.scalars(select(AgentDraft))}

    resp = admin.get(f"/agents/tasks/{task_id}")
    page = html.unescape(resp.text)
    assert "New employee: Ngozi Okafor" in page and "Confirm all (3)" in page
    assert "Left for you to fill" in page and 'name="f_nin"' in page
    assert 'value="0803 123 4567"' in page
    assert "Suggested" in page and "Check them before confirming." in page

    r = _post(
        admin, f"/agents/drafts/{drafts[1]}/confirm", {"f_first_name": "", "f_last_name": "Okafor"}
    )
    assert r.status_code == 422 and "This is required." in r.text
    r = _post(
        admin,
        f"/agents/drafts/{drafts[1]}/confirm",
        {
            "f_first_name": "Ngozi",
            "f_last_name": "Okafor",
            "f_phone": "0803 999 9999",
            "f_bvn": "22222222222",
        },
    )
    assert r.status_code == 200 and "Confirmed." in r.text
    with session_scope() as db:
        employee = db.scalars(select(Employee).where(Employee.first_name == "Ngozi")).one()
        assert employee.phone == "0803 999 9999" and employee.bvn_encrypted
        assert "22222222222" not in str(db.get(AgentDraft, uuid.UUID(drafts[1])).values)
    r = _post(admin, f"/agents/drafts/{drafts[3]}/discard")
    assert r.status_code == 200 and "Draft discarded." in r.text
    r = _post(admin, f"/agents/tasks/{task_id}/confirm-all")
    assert r.status_code == 422 and "Choose the hiring manager." in html.unescape(r.text)
    r = _post(
        admin,
        f"/agents/drafts/{drafts[2]}/confirm",
        {"f_hiring_manager_id": str(employee.id), "f_reason": "Lekki is busy."},
    )
    assert r.status_code == 200 and "Confirmed." in r.text
    page = html.unescape(admin.get(f"/agents/tasks/{task_id}").text)
    assert page.count("Confirmed") >= 2 and "Discarded" in page


def test_files_are_attached_on_the_tasks_page(
    admin: TestClient,  # noqa: F811
    brain: Brain,
    scanner: object,  # noqa: F811
) -> None:
    _turn_on(admin, ("directory", "attached_documents"))
    role = _role()
    _post(
        admin,
        "/agents/settings/agents",
        {"name": "Ada", "job": "HR agent", "role_id": role, "is_active": "on"},
    )
    with session_scope() as db:
        agent_id = str(db.scalars(select(Agent.id)).one())
    page = html.unescape(admin.get("/agents/tasks").text)
    assert 'name="files"' in page and "Attached files go to the AI provider" in page
    r = admin.post(
        "/agents/tasks",
        data={"agent_id": agent_id, "request": "What's in this note?"},
        files=[
            ("files", ("note.txt", b"Deliver 20 cartons to Lekki on Friday.", "text/plain")),
            ("files", ("costs.csv", b"Item,Amount\nDiesel,45000\n", "text/csv")),
        ],
        headers={"X-CSRF-Token": csrf_token(admin)},
    )
    assert r.status_code == 200, r.text[:300]
    page = html.unescape(r.text)
    assert "note.txt" in page and "costs.csv" in page and "Checking for viruses…" in page
    with session_scope() as db:
        task = db.scalars(select(AgentTask)).one()
        assert [a["name"] for a in task.attachments] == ["note.txt", "costs.csv"]
    rows = html.unescape(admin.get("/agents/tasks?tab=all").text)
    assert "What's in this note?" in rows


def test_an_agent_in_chat(admin: TestClient, brain: Brain) -> None:  # noqa: F811
    """18d: the agent is listed for a direct message, the page says it's an AI agent and
    what it's doing, its question comes back with a card, and the phone app lists it."""
    from tests.web.test_chat_screens import _hx

    _turn_on(admin)
    _post(
        admin,
        "/agents/settings/agents",
        {"name": "Ada", "job": "HR agent", "role_id": _role(), "is_active": "on"},
    )
    with session_scope() as db:
        agent_user = str(db.scalars(select(Agent.user_id)).one())
    new = html.unescape(admin.get("/chat/new").text)
    assert '<optgroup label="AI agents">' in new and "Ada · HR agent" in new
    assert new.count("HR agent") == 1  # not offered for groups
    assert {"user_id": agent_user, "name": "Ada", "job": "HR agent"} in admin.get(
        "/api/v1/chat/people"
    ).json()["agents"]

    r = _post(admin, "/chat/new/direct", {"person_id": agent_user})
    assert r.status_code == 200
    cid = str(r.url).rstrip("/").rsplit("/", 1)[-1]
    page = html.unescape(r.text)
    assert "AI agent" in page and "HR agent" in page
    assert "Ask Ada (agent) to look something up or draft a change" in page
    assert "Nothing changes until you confirm." in page and "Seen by" not in page

    brain.turns = [looks("find_people", query="Amaka"), says("Which Amaka?", kind="question")]
    r = admin.post(
        f"/chat/{cid}/messages",
        data={"body": "Find Amaka's email"},
        files={"file": ("", b"", "application/octet-stream")},
        headers=_hx(admin),
    )
    assert r.status_code == 204
    status = html.unescape(admin.get(f"/chat/{cid}/bot").text)
    assert "Ada is working on TSK-" in status and 'hx-trigger="every 6s"' in status
    with session_scope() as db:
        task = db.scalars(select(AgentTask)).one()
        run.settle(db, task.id)
        number, task_id = task.number, task.id
    stream = html.unescape(admin.get(f"/chat/{cid}/messages").text)
    assert "Which Amaka?" in stream and "data-chat-card" in stream and "#bot" in stream
    assert f'href="/agents/tasks/{task_id}"' in stream and f"Open {number}" in stream
    status = html.unescape(admin.get(f"/chat/{cid}/bot").text)
    assert f"Waiting for your answer on {number}" in status and "every 6s" not in status
    page = html.unescape(admin.get(f"/chat/{cid}").text)
    assert f'href="/agents/tasks/{task_id}"' in page  # the header links to the task
    listing = html.unescape(admin.get("/chat/list").text)
    assert "Ada (agent)" in listing and ">AI agent</span>" in listing
    api = admin.get(f"/api/v1/chat/{cid}/messages").json()
    assert any(m["card"] and m["body"] == "Which Amaka?" for m in api["messages"])


def test_line_items_and_a_reply_on_the_task_page(admin: TestClient, brain: Brain) -> None:  # noqa: F811
    """18e and 18f: a bill's lines show as a table whose cells are corrected through the
    form (kept when confirming fails); a reply shows with Copy and its figures."""
    import json

    from app.modules.agents.models import AgentDraft
    from tests.agents.test_finance_drafts import FINANCE_AGENT

    _turn_on(admin, ("directory", "business_records"))
    with session_scope() as db:
        role = str(make_role(db, "Finance drafts", FINANCE_AGENT).id)
    _post(
        admin,
        "/agents/settings/agents",
        {"name": "Femi", "job": "Finance agent", "role_id": role, "is_active": "on"},
    )
    with session_scope() as db:
        agent_id = str(db.scalars(select(Agent.id)).one())
    brain.turns = [
        looks(
            "draft_supplier_bill",
            supplier_id="Nobody on file",
            supplier_reference="LOS-778",
            bill_date="2026-09-12",
            lines=[{"description": "A4 paper, boxes", "quantity": "8", "unit_price": "10000"}],
            suggested=["lines.0.unit_price"],
        ),
        looks(
            "write_reply",
            to="Bisi",
            language="English",
            body="Dear Bisi,\n\nThe balance is ₦118,250.00.\n\nKind regards,",
            figures=[{"label": "Balance", "value": "₦118,250.00", "link": "/finance/customers"}],
        ),
        says("A bill to confirm and a reply to copy."),
    ]
    _give(admin, {"agent_id": agent_id, "request": "Record this invoice and answer Bisi"})
    with session_scope() as db:
        task_id = db.scalars(select(AgentTask.id)).one()
        run.settle(db, task_id)
        draft_id = db.scalars(select(AgentDraft.id)).one()
    page = html.unescape(admin.get(f"/agents/tasks/{task_id}").text)
    assert 'name="f_lines.0.description"' in page and 'value="A4 paper, boxes"' in page
    assert 'name="f_lines.1.description"' in page  # an empty row to add a line
    assert 'name="f_lines.0.order_line_id"' in page and 'type="hidden"' in page
    assert "Reply to Bisi" in page and "Copy reply" in page and "Figures to check" in page
    assert 'data-copy-from="reply-1"' in page and "Kind regards," in page

    r = _post(
        admin,
        f"/agents/drafts/{draft_id}/confirm",
        {
            "f_supplier_id": "",
            "f_supplier_reference": "LOS-778",
            "f_bill_date": "2026-09-12",
            "f_lines.0.description": "A4 paper, boxes",
            "f_lines.0.quantity": "8",
            "f_lines.0.unit_price": "9500",
            "f_lines.1.description": "",
        },
    )
    assert r.status_code == 422
    with session_scope() as db:
        draft = db.get(AgentDraft, uuid.UUID(str(draft_id)))
        assert draft is not None and draft.status == "pending"
        assert json.loads(draft.values["lines"]) == [
            {"description": "A4 paper, boxes", "quantity": "8", "unit_price": "9500"}
        ]
