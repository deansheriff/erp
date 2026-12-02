"""Announcements (Phase 14b, ADR 0036): audiences within the poster's scope, who it
reaches, reading, acknowledging and withdrawing."""

import pytest
from sqlalchemy import select

from app.core.errors import NotFound, PermissionDenied, ValidationFailed
from app.modules.announcements import service
from app.modules.announcements.models import AnnouncementRecipient
from app.notifications.models import Notification
from app.org.models import Branch, Position
from tests.announcements.conftest import department_poster
from tests.hr.conftest import Hr

pytestmark = pytest.mark.db


def _data(audience: str = "everyone", **extra: object) -> service.AnnouncementInput:
    values: dict[str, object] = {
        "title": "Year-end closing schedule",
        "body": "Expense claims close on 18 December.",
        "audience": audience,
        "department_ids": [],
        "branch_ids": [],
        "requires_ack": True,
    }
    values.update(extra)
    return service.AnnouncementInput(**values)  # type: ignore[arg-type]


def _reached(hr: Hr, announcement_id: object) -> set[str]:
    by_user = {u: name for name, u in hr.org.users.items()}
    rows = hr.db.scalars(
        select(AnnouncementRecipient.user_id).where(
            AnnouncementRecipient.announcement_id == announcement_id
        )
    )
    return {by_user[u] for u in rows if u in by_user}


def test_everyone_hears_and_the_poster_sees_who_acknowledged(staff: Hr) -> None:
    db = staff.db
    announcement_id = service.post(db, staff.actor("Chi"), _data())
    reached = _reached(staff, announcement_id)
    assert "Chi" not in reached and {"Ada", "Efe", "Dayo"} <= reached
    note = db.scalars(
        select(Notification).where(Notification.user_id == staff.org.users["Efe"])
    ).one()
    assert note.kind == "announcement"
    assert note.title == "Announcement: Year-end closing schedule"
    assert note.context == "From Chi Test · please acknowledge"

    efe = staff.actor("Efe")
    [row] = service.feed(db, efe, "to_acknowledge")
    assert (row.read, row.acknowledged) == (False, False)
    assert service.get(db, efe, announcement_id).view.read is True
    service.acknowledge(db, efe, announcement_id)
    assert service.feed(db, efe, "to_acknowledge") == []
    assert service.to_acknowledge(db, staff.org.users["Ada"]) == 1

    done, waiting = service.acknowledgements(db, staff.actor("Chi"), announcement_id)
    assert [a.name for a in done] == ["Efe Test"]
    assert "Ada Test" in [a.name for a in waiting]
    with pytest.raises(NotFound):  # only the poster sees the list
        service.acknowledgements(db, efe, announcement_id)


def test_a_department_poster_reaches_only_their_departments(staff: Hr) -> None:
    db, org = staff.db, staff.org
    department_poster(staff, "Bola")
    choices = service.audience_choices(db, staff.actor("Bola"))
    assert choices.everyone is False and choices.branches == []
    assert {d for d, _ in choices.departments} == {org.departments["FIN"], org.departments["TRE"]}

    with pytest.raises(ValidationFailed) as exc:
        service.post(db, staff.actor("Bola"), _data())
    assert "own departments" in (exc.value.field_errors or {})["audience"]
    with pytest.raises(ValidationFailed):
        service.post(
            db,
            staff.actor("Bola"),
            _data("chosen", department_ids=[str(org.departments["HR"])]),
        )
    announcement_id = service.post(
        db, staff.actor("Bola"), _data("chosen", department_ids=[str(org.departments["FIN"])])
    )
    # Finance includes Treasury below it, so Femi hears too; HR and Ada don't.
    assert _reached(staff, announcement_id) == {"Gbenga", "Efe", "Femi"}


def test_a_branch_audience_and_people_without_permission(staff: Hr) -> None:
    db, org = staff.db, staff.org
    branch = Branch(code="IKJ", name="Ikeja")
    db.add(branch)
    db.flush()
    position = db.get(Position, org.positions["HR Officer"])
    assert position is not None
    position.branch_id = branch.id
    db.flush()
    announcement_id = service.post(
        db, staff.actor("Chi"), _data("chosen", branch_ids=[str(branch.id)], requires_ack=False)
    )
    assert _reached(staff, announcement_id) == {"Dayo"}
    with pytest.raises(PermissionDenied):  # Efe holds no posting permission
        service.post(db, staff.actor("Efe"), _data())


def test_only_recipients_read_it_and_withdrawing_hides_it(staff: Hr) -> None:
    db, org = staff.db, staff.org
    announcement_id = service.post(
        db,
        staff.actor("Chi"),
        _data("chosen", department_ids=[str(org.departments["HR"])], requires_ack=False),
    )
    with pytest.raises(NotFound):  # Efe is in Finance
        service.get(db, staff.actor("Efe"), announcement_id)
    with pytest.raises(NotFound):  # nothing to acknowledge on this one
        service.acknowledge(db, staff.actor("Dayo"), announcement_id)
    assert [a.title for a in service.feed(db, staff.actor("Dayo"))] == ["Year-end closing schedule"]
    with pytest.raises(NotFound):  # only the poster withdraws
        service.withdraw(db, staff.actor("Dayo"), announcement_id)
    service.withdraw(db, staff.actor("Chi"), announcement_id)
    assert service.feed(db, staff.actor("Dayo")) == []
    [mine] = service.feed(db, staff.actor("Chi"), "mine")
    assert mine.withdrawn is True


def test_titles_bodies_and_audiences_are_checked(staff: Hr) -> None:
    with pytest.raises(ValidationFailed) as exc:
        service.post(staff.db, staff.actor("Chi"), _data("chosen", title=" ", body=""))
    assert set(exc.value.field_errors or {}) == {"title", "body", "audience"}
