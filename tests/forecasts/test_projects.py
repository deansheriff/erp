"""Stage 20b (ADR 0043): where a project is heading, and who hears about it."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.errors import NotFound, PermissionDenied
from app.modules.checks import common as checks
from app.modules.checks import outlook, review, sweep
from app.modules.checks.models import Warning
from app.modules.forecasts import projects
from app.modules.projects import projects as records
from app.modules.projects import service as project_service
from app.modules.projects.projects import TaskInput
from app.notifications.models import Notification
from tests.checks.conftest import turn_on
from tests.projects.conftest import Work

pytestmark = pytest.mark.db
D = Decimal


def _tasks(w: Work, project, done: int, total: int) -> None:  # type: ignore[no-untyped-def]
    for n in range(total):
        status = "done" if n < done else "todo"
        data = TaskInput(f"Task {n}", "", "", None, status, "")
        records.save_task(w.db, w.actor("Chi"), project, None, data)


def _spend(monkeypatch: pytest.MonkeyPatch, cost: str) -> None:
    real = project_service.forecasts.figures

    def figures(db, ids):  # type: ignore[no-untyped-def]
        from dataclasses import replace

        return {
            k: replace(v, actual={**v.actual, "labour": D(cost)}) for k, v in real(db, ids).items()
        }

    monkeypatch.setattr(project_service.forecasts, "figures", figures)


def test_the_pace_so_far_gives_the_cost_and_the_finish(
    work: Work, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = work.project()  # 1 October to 31 December, budget ₦350,000
    _spend(monkeypatch, "200000")
    early = projects.one(work.db, project)
    # No tasks: 69 of its 91 days have passed, so the cost only.
    assert early is not None and early.percent == 75 and early.finish is None
    _tasks(work, project, 2, 5)
    p = projects.one(work.db, project)
    assert p is not None and (p.done, p.tasks, p.percent) == (2, 5, 40)
    assert p.final_cost == D("500000.00") and p.over == D("150000.00") and p.over_percent == 42
    assert p.finish == date(2027, 3, 22)  # 69 days for 40% is 172 in all
    assert p.warns_cost and p.warns_finish
    assert p.summary == "At this pace it will cost more and finish later than planned."


def test_nothing_is_forecast_before_a_tenth_is_done(work: Work) -> None:
    project = work.project()
    _tasks(work, project, 0, 5)
    p = projects.one(work.db, project)
    assert p is not None and p.final_cost is None and p.finish is None
    assert not p.warns_cost and p.warns_finish  # the milestone of 15 October isn't done
    records.move(work.db, work.actor("Chi"), project, "on_hold")
    assert projects.one(work.db, project) is None


def test_warnings_go_to_the_projects_own_manager(
    work: Work, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = work.db
    project = work.project()
    _tasks(work, project, 2, 5)
    _spend(monkeypatch, "200000")
    over, late = (
        outlook.over_budget(db, checks.clock.now()),
        outlook.finishing_late(db, checks.clock.now()),
    )
    assert over[0].reason.startswith("Heading for ₦500,000.00, 42% over its ₦350,000.00 budget")
    assert "Heading to finish on 22 Mar 2027, 81 days late." in late[0].reason
    assert 'The milestone "Design sign-off" was due on 15 Oct 2026' in late[0].reason

    turn_on(db, forecasts=True)
    assert sweep.run(db) == 0  # only the nightly look forecasts
    sweep.run(db, full=True)
    rows = {w.check: w for w in db.scalars(select(Warning))}
    assert set(rows) == {"over", "finish"}
    chi = work.actor("Chi")
    assert rows["over"].owner_id == chi.user_id
    seen = select(Warning.check).where(checks.visible(db, chi, checks.reviewable(db, chi)))
    assert set(db.scalars(seen)) == {"over", "finish"}
    with pytest.raises(PermissionDenied):
        review.get(db, work.actor("Dayo"), rows["over"].id)
    with pytest.raises(NotFound):  # Bola reviews money, not projects
        review.get(db, work.actor("Bola"), rows["over"].id)
    review.decide(db, chi, rows["over"].id, decision="fine", note="Agreed with the client")

    common_row = checks.settings(db)
    common_row.message_on = None
    db.flush()
    assert sweep.morning_message(db) == 1
    note = db.scalars(select(Notification).where(Notification.user_id == chi.user_id)).all()
    assert any("warning" in n.title.lower() for n in note)
