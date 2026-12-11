"""Files on a task (ADR 0041, 18c): attaching needs the Attached documents kind; the agent
waits for the virus check; PDFs, Word, CSV and spreadsheets go as text, photos and scans
as files the model reads; an infected file stops the task; an attached CV is filed on a
new employee's record; files go 30 days after the task ends (a filed CV stays)."""

import io
import uuid
from datetime import timedelta

import pytest
from openpyxl import Workbook
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import select

from app.core import clock
from app.core.errors import ValidationFailed
from app.files import storage
from app.files.models import FileLink, StoredFile
from app.modules.agents import run, setup, work
from app.modules.agents.models import AgentDraft, AgentTask
from app.modules.agents.setup import AgentInput
from app.modules.assistant.models import KINDS
from app.modules.hr.models import EmployeeDocument
from tests.agents.conftest import Ag, looks, make_role, says
from tests.agents.test_drafts import HR_AGENT
from tests.files.conftest import EICAR, png

pytestmark = pytest.mark.db


def _pdf(text: str) -> bytes:
    out = io.BytesIO()
    canvas = Canvas(out)
    y = 800
    for line in text.split("\n"):
        canvas.drawString(72, y, line)
        y -= 16
    canvas.showPage()
    canvas.save()
    return out.getvalue()


def _xlsx() -> bytes:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Invoices"
    sheet.append(["Supplier", "Amount"])
    sheet.append(["Lagos Office Supplies", 86500])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


CV = _pdf(
    "Ngozi Okafor\nSales Executive\nngozi@example.com\n5 years selling office equipment in Lagos."
)


def _clean(ag: Ag, task: AgentTask) -> None:
    """What the virus check does for a clean file."""
    for a in task.attachments:
        row = ag.db.get(StoredFile, uuid.UUID(a["id"]))
        assert row is not None
        storage.copy(storage.quarantine_bucket(), storage.clean_bucket(), row.storage_key)
        row.status = "clean"
    ag.db.flush()


def _give(ag: Ag, request: str, *uploads: tuple[str, str, bytes]) -> AgentTask:
    task_id = work.give(
        ag.db,
        ag.actor("Chi"),
        ag.agent_id,
        request,
        [work.Upload(name, kind, data) for name, kind, data in uploads],
    )
    task = ag.db.get(AgentTask, task_id)
    assert task is not None
    return task


def test_attaching_needs_the_kind_and_the_limits(ag: Ag, scanner: object) -> None:
    ag.enable(tuple(k for k in KINDS if k != "attached_documents"))
    with pytest.raises(ValidationFailed) as exc:
        _give(ag, "Read this CV", ("cv.pdf", "application/pdf", CV))
    assert "Attached documents" in (exc.value.field_errors or {})["files"]
    ag.enable()
    too_many = [(f"cv{i}.pdf", "application/pdf", CV) for i in range(6)]
    with pytest.raises(ValidationFailed, match=""):
        _give(ag, "Read these", *too_many)
    with pytest.raises(ValidationFailed) as exc:
        _give(ag, "Read this", ("page.html", "text/html", b"<svg onload=alert(1)>"))
    assert "page.html" in (exc.value.field_errors or {})["files"]


def test_the_agent_reads_attachments_once_they_pass_the_virus_check(
    ag: Ag, scanner: object
) -> None:
    ag.brain.turns = [says("Read them.")]
    task = _give(
        ag,
        "Summarise these",
        ("cv.pdf", "application/pdf", CV),
        ("costs.csv", "text/csv", b"Item,Amount\nDiesel,45000\nPaper,12000\n"),
        ("invoices.xlsx", "application/octet-stream", _xlsx()),
        ("receipt.png", "image/png", png()),
    )
    assert [a["name"] for a in task.attachments] == [
        "cv.pdf",
        "costs.csv",
        "invoices.xlsx",
        "receipt.png",
    ]
    assert task.transcript[0]["files"] == [a["id"] for a in task.attachments]
    assert run.step(ag.db, task.id) is False
    assert task.status == "queued" and ag.brain.calls == []  # waiting for the virus check
    _clean(ag, task)
    run.settle(ag.db, task.id)
    assert task.status == "done"
    first = ag.brain.calls[0]["messages"][0]
    assert '<document name="cv.pdf">' in first["content"] and "Ngozi Okafor" in first["content"]
    assert "Diesel | 45000" in first["content"]
    assert (
        "Sheet: Invoices" in first["content"]
        and "Lagos Office Supplies | 86500" in first["content"]
    )
    assert [a["mime"] for a in first["attachments"]] == ["image/png"]
    assert "files" not in first
    states = work.file_states(ag.db, task)
    assert {label for _, label in states.values()} == {"Ready"}


def test_an_infected_file_stops_the_task(ag: Ag, scanner: object) -> None:
    task = _give(ag, "Read this", ("note.txt", "text/plain", EICAR))
    row = ag.db.get(StoredFile, uuid.UUID(task.attachments[0]["id"]))
    assert row is not None
    row.status = "infected"
    run.settle(ag.db, task.id)
    assert task.status == "failed" and "note.txt didn't pass the virus check" in (task.error or "")
    assert ag.brain.calls == []


def test_an_attached_cv_is_filed_on_the_new_employee(ag: Ag, scanner: object) -> None:
    role = make_role(ag.db, "HR drafts", HR_AGENT)
    setup.save(
        ag.db, ag.actor("Ada"), ag.agent_id, AgentInput("Femi", "HR agent", "", str(role.id), True)
    )
    ag.brain.turns = [
        looks("draft_new_employee", first_name="Ngozi", last_name="Okafor", cv_attachment="cv.pdf"),
        says("Drafted from the CV."),
    ]
    task = _give(ag, "Add her from this CV", ("cv.pdf", "application/pdf", CV))
    _clean(ag, task)
    run.settle(ag.db, task.id)
    [draft] = ag.db.scalars(select(AgentDraft).where(AgentDraft.task_id == task.id)).all()
    file_id = task.attachments[0]["id"]
    assert draft.values["cv_attachment"] == f"file:{file_id}"
    with pytest.raises(ValidationFailed, match=""):  # only a file on this task
        work.confirm(ag.db, ag.actor("Chi"), draft.id, {"cv_attachment": f"file:{uuid.uuid4()}"})
    work.confirm(ag.db, ag.actor("Chi"), draft.id, {"cv_attachment": f"file:{file_id}"})
    employee_id = uuid.UUID(draft.result_id or "")
    doc = ag.db.scalars(
        select(EmployeeDocument).where(EmployeeDocument.employee_id == employee_id)
    ).one()
    assert doc.title == "CV (from an agent's task)"
    assert ag.db.scalar(
        select(FileLink.id).where(
            FileLink.file_id == uuid.UUID(file_id), FileLink.entity_id == str(employee_id)
        )
    )

    # 30 days after the task ends the task's files go; the filed CV stays.
    other = _give(ag, "Look at this", ("costs.csv", "text/csv", b"a,b\n1,2\n"))
    for t in (task, other):
        t.status, t.finished_at = "done", clock.now() - timedelta(days=31)
    assert work.remove_old_files(ag.db) == 2
    kept = ag.db.get(StoredFile, uuid.UUID(file_id))
    gone = ag.db.get(StoredFile, uuid.UUID(other.attachments[0]["id"]))
    assert kept is not None and kept.status != "deleted"
    assert gone is not None and gone.status == "deleted"
    assert all(a.get("removed") for a in other.attachments)
    assert work.remove_old_files(ag.db) == 0
