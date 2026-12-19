"""Agents in the phone app (Phase 18g): the API behind the app's Tasks screens. Giving a
task with a photo, answering a question, confirming and discarding drafts (line items
shown, not edited), copying a reply; people who may not give tasks see none of it."""

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.db import session_scope
from app.files import storage
from app.files.models import StoredFile
from app.modules.agents import run
from app.modules.agents.models import Agent, AgentDraft, AgentTask
from tests.agents.conftest import Brain, looks, make_role, says
from tests.conftest import csrf_token
from tests.files.conftest import scanner  # noqa: F401  (fixture)
from tests.notifications.test_app_api import _employee_phone
from tests.web.test_agent_screens import _post, _role, _turn_on, brain  # noqa: F401
from tests.web.test_app_api_14e import PNG
from tests.web.test_finance_screens import admin  # noqa: F401  (fixture)

pytestmark = pytest.mark.db


def _h(client: TestClient) -> dict[str, str]:
    """The admin uses their web session here: API calls with the cookie carry the CSRF
    header, as the phone's calls carry its token."""
    return {"X-CSRF-Token": csrf_token(client)}


def _agent(admin: TestClient, role: str, name: str = "Ada", job: str = "HR agent") -> str:  # noqa: F811
    _post(
        admin,
        "/agents/settings/agents",
        {"name": name, "job": job, "role_id": role, "is_active": "on"},
    )
    with session_scope() as db:
        return str(db.scalars(select(Agent.id).where(Agent.name == name)).one())


def _settle(*, scan: bool = False) -> str:
    """Run the agent; with `scan`, the attached files pass the virus check first."""
    with session_scope() as db:
        task = db.scalars(select(AgentTask).order_by(AgentTask.created_at.desc())).first()
        assert task is not None
        for a in task.attachments if scan else ():
            row = db.get(StoredFile, uuid.UUID(a["id"]))
            assert row is not None
            storage.copy(storage.quarantine_bucket(), storage.clean_bucket(), row.storage_key)
            row.status = "clean"
        db.flush()
        run.settle(db, task.id)
        return str(task.id)


def test_people_who_cant_give_tasks_see_none(client: TestClient, installed: Any) -> None:
    phone = _employee_phone(client, installed)
    summary = client.get("/api/v1/agents/summary", headers=phone)
    assert summary.status_code == 200 and summary.json() == {"can_give": False, "waiting": 0}
    assert client.get("/api/v1/agents/tasks", headers=phone).status_code == 403
    assert client.get(f"/api/v1/agents/tasks/{uuid.uuid4()}", headers=phone).status_code == 403


def test_a_task_from_the_phone(
    admin: TestClient,  # noqa: F811
    brain: Brain,  # noqa: F811
    scanner: object,  # noqa: F811
) -> None:
    _turn_on(admin, ("directory", "attached_documents"))
    agent_id = _agent(admin, _role())
    listing = admin.get("/api/v1/agents/tasks", headers=_h(admin)).json()
    assert [a["name"] for a in listing["agents"]] == ["Ada"]
    assert listing["agents"][0]["areas"] and listing["tasks"] == []
    assert listing["max_files"] == 5 and listing["tasks_left"] == listing["task_cap"]
    assert [t["key"] for t in listing["tabs"]] == ["waiting", "working", "done", "all"]

    r = admin.post(
        "/api/v1/agents/tasks",
        data={"agent_id": agent_id, "request": ""},
        files=[("files", ("", b"", "application/octet-stream"))],
        headers=_h(admin),
    )
    assert r.status_code == 422 and r.json()["error"]["fields"]["request"] == "Say what you need."

    brain.turns = [looks("find_people", query="Amaka"), says("Which **Amaka**?", kind="question")]
    r = admin.post(
        "/api/v1/agents/tasks",
        data={"agent_id": agent_id, "request": "Who is in this photo?"},
        files=[("files", ("photo.png", PNG, "image/png"))],
        headers=_h(admin),
    )
    assert r.status_code == 200, r.text
    task_id = r.json()["id"]
    working = admin.get(f"/api/v1/agents/tasks/{task_id}", headers=_h(admin)).json()
    assert working["task"]["working"] and working["task"]["composer"] is None
    request = working["events"][0]
    assert request["kind"] == "request" and request["files"][0]["name"] == "photo.png"
    assert request["files"][0]["state"] == "Checking for viruses…"
    assert working["task"]["checking_files"]

    _settle(scan=True)
    view = admin.get(f"/api/v1/agents/tasks/{task_id}", headers=_h(admin)).json()
    assert view["events"][0]["files"][0]["state"] == "Ready"
    assert view["task"]["badge"] == {"label": "Needs your answer", "tone": "warning"}
    assert view["task"]["composer"] == "answer" and view["task"]["can_cancel"]
    question = view["events"][-1]
    assert question["kind"] == "question" and question["open"]
    assert question["text"] == "Which Amaka?"  # Markdown is plain text on the phone
    summary = admin.get("/api/v1/agents/summary", headers=_h(admin)).json()
    assert summary == {"can_give": True, "waiting": 1}

    r = admin.post(f"/api/v1/agents/tasks/{task_id}/reply", json={"text": ""}, headers=_h(admin))
    assert r.status_code == 422 and r.json()["error"]["fields"]["reply"] == "Write your reply."
    brain.turns = [says("Amaka works in Sales.\n\n- Lekki\n- Ikeja")]
    r = admin.post(
        f"/api/v1/agents/tasks/{task_id}/reply", json={"text": "Amaka Okafor"}, headers=_h(admin)
    )
    assert r.status_code == 200 and r.json()["task"]["status"] == "queued"
    _settle()
    done = admin.get(f"/api/v1/agents/tasks/{task_id}", headers=_h(admin)).json()
    assert done["task"]["status"] == "done" and done["task"]["composer"] == "more"
    assert not done["task"]["can_cancel"]
    assert done["events"][-1]["text"] == "Amaka works in Sales.\n\n• Lekki\n• Ikeja"
    rows = admin.get("/api/v1/agents/tasks?tab=done", headers=_h(admin)).json()["tasks"]
    assert [t["number"] for t in rows] == [done["task"]["number"]]

    r = admin.post(f"/api/v1/agents/tasks/{task_id}/cancel", headers=_h(admin))
    assert r.status_code == 409 and "already ended" in r.json()["error"]["message"]


def test_drafts_from_the_phone(admin: TestClient, brain: Brain) -> None:  # noqa: F811
    from app.modules.hr.models import Employee
    from tests.agents.test_drafts import HR_AGENT

    _turn_on(admin, ("directory", "personal_details", "business_records"))
    with session_scope() as db:
        role = str(make_role(db, "HR drafts", HR_AGENT).id)
    agent_id = _agent(admin, role)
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
    admin.post(
        "/api/v1/agents/tasks",
        data={"agent_id": agent_id, "request": "Add Ngozi and raise two requisitions"},
        files=[("files", ("", b"", "application/octet-stream"))],
        headers=_h(admin),
    )
    task_id = _settle()
    view = admin.get(f"/api/v1/agents/tasks/{task_id}", headers=_h(admin)).json()
    assert view["pending"] == 3 and view["task"]["badge"]["label"] == "Drafts to confirm"
    first, second, third = view["drafts"]
    assert first["title"] == "New employee: Ngozi Okafor" and first["expires_in"] is not None
    fields = {f["name"]: f for f in first["fields"]}
    assert fields["phone"]["value"] == "0803 123 4567"
    assert fields["bvn"]["blank"] and fields["bvn"]["value"] == ""  # left for the person
    assert fields["employment_type"]["suggested"]
    assert fields["employment_type"]["options"]  # a choice list

    r = admin.post(
        f"/api/v1/agents/drafts/{first['id']}/confirm",
        json={"values": {"first_name": "", "last_name": "Okafor"}},
        headers=_h(admin),
    )
    assert r.status_code == 422 and r.json()["error"]["fields"]["first_name"] == "This is required."
    r = admin.post(
        f"/api/v1/agents/drafts/{first['id']}/confirm",
        json={
            "values": {
                "first_name": "Ngozi",
                "last_name": "Okafor",
                "phone": "0803 999 9999",
                "bvn": "22222222222",
            }
        },
        headers=_h(admin),
    )
    assert r.status_code == 200, r.text
    assert r.json()["drafts"][0]["status"] == "confirmed"
    with session_scope() as db:
        employee = db.scalars(select(Employee).where(Employee.first_name == "Ngozi")).one()
        assert employee.phone == "0803 999 9999" and employee.bvn_encrypted
        draft = db.get(AgentDraft, uuid.UUID(first["id"]))
        assert draft is not None and "22222222222" not in str(draft.values)

    r = admin.post(f"/api/v1/agents/drafts/{third['id']}/discard", headers=_h(admin))
    assert r.status_code == 200 and r.json()["drafts"][2]["status"] == "discarded"
    r = admin.post(f"/api/v1/agents/tasks/{task_id}/confirm-all", headers=_h(admin))
    body = r.json()
    assert r.status_code == 200 and body["confirmed"] == 0
    assert body["stopped_at"] == second["id"] and body["problem"] == "Choose the hiring manager."
    r = admin.post(
        f"/api/v1/agents/drafts/{second['id']}/confirm",
        json={"values": {"hiring_manager_id": str(employee.id), "reason": "Lekki is busy."}},
        headers=_h(admin),
    )
    assert r.status_code == 200 and r.json()["pending"] == 0
    r = admin.post(f"/api/v1/agents/drafts/{second['id']}/discard", headers=_h(admin))
    assert r.status_code == 409


def test_line_items_and_a_reply_on_the_phone(admin: TestClient, brain: Brain) -> None:  # noqa: F811
    from tests.agents.test_finance_drafts import FINANCE_AGENT

    _turn_on(admin, ("directory", "business_records"))
    with session_scope() as db:
        role = str(make_role(db, "Finance drafts", FINANCE_AGENT).id)
    agent_id = _agent(admin, role, "Femi", "Finance agent")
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
    admin.post(
        "/api/v1/agents/tasks",
        data={"agent_id": agent_id, "request": "Record this invoice and answer Bisi"},
        files=[("files", ("", b"", "application/octet-stream"))],
        headers=_h(admin),
    )
    task_id = _settle()
    view = admin.get(f"/api/v1/agents/tasks/{task_id}", headers=_h(admin)).json()
    (bill,) = view["drafts"]
    assert "lines" not in {f["name"] for f in bill["fields"]}
    (lines,) = bill["lines"]
    assert "order_line_id" not in {c["name"] for c in lines["columns"]}  # hidden column
    assert lines["rows"][0]["description"] == "A4 paper, boxes"
    assert lines["rows"][0]["unit_price"] == "10000"
    (reply,) = view["replies"]
    assert reply["recipient"] == "Bisi" and "Kind regards," in reply["body"]
    assert reply["figures"] == [
        {"label": "Balance", "value": "₦118,250.00", "link": "/finance/customers"}
    ]

    # The phone can't change line items: a "lines" value it sends is ignored.
    r = admin.post(
        f"/api/v1/agents/drafts/{bill['id']}/confirm",
        json={"values": {"lines": "[]", "supplier_reference": "LOS-779"}},
        headers=_h(admin),
    )
    assert r.status_code == 422
    with session_scope() as db:
        draft = db.get(AgentDraft, uuid.UUID(bill["id"]))
        assert draft is not None and draft.status == "pending"
        assert "A4 paper" in draft.values["lines"]
        assert draft.values["supplier_reference"] == "LOS-779"  # kept for the next try
