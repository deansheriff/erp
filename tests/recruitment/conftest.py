"""Recruitment fixtures: the HR fixture organisation (tests/hr) with two vacancies and a
second HR Manager.

    Head of Finance (Bola, Line Manager)
    └── Finance Manager (Gbenga acting)
        └── Accounts Officer           vacant (Bola's team)
    Head of HR (Chi, HR Manager)
    └── HR Assistant                   vacant (not Bola's team)

Ada is also an HR Manager, so she can approve what Chi raises. Dayo is an HR Officer.
The Ikeja branch exists.
"""

import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy.orm import Session

from app.identity.models import User
from app.identity.schemas import Actor
from app.modules.recruitment import jobs, requisitions
from app.modules.recruitment.jobs import JobInput
from app.modules.recruitment.requisitions import RequisitionInput
from app.org.models import Branch, Position
from tests.authz.conftest import People, people  # noqa: F401  (re-exported fixtures)
from tests.hr.conftest import Hr, hr  # noqa: F401
from tests.org.conftest import Org, org  # noqa: F401


@dataclass
class Rec:
    hr: Hr
    branch: uuid.UUID
    accounts_officer: uuid.UUID
    hr_assistant: uuid.UUID

    @property
    def db(self) -> Session:
        return self.hr.db

    def actor(self, who: str) -> Actor:
        return self.hr.actor(who)

    def employee(self, who: str) -> uuid.UUID:
        return self.hr.employee(who)

    def position(self, title: str) -> uuid.UUID:
        return self.hr.org.positions[title]

    def raise_for(
        self, who: str, position: uuid.UUID, *, send: bool = True, **extra: str
    ) -> uuid.UUID:
        data = RequisitionInput(
            kind="existing",
            position_id=str(position),
            openings=extra.get("openings", "1"),
            hiring_manager_id=str(self.employee(extra.get("manager", who))),
            reason=extra.get("reason", "Efe moves to Treasury in January."),
            budget_min=extra.get("budget_min", ""),
            budget_max=extra.get("budget_max", ""),
        )
        return requisitions.save(self.db, self.actor(who), None, data, submit=send)

    def approved(self, **extra: str) -> uuid.UUID:
        rid = self.raise_for("Bola", self.accounts_officer, **extra)
        requisitions.decide(self.db, self.actor("Chi"), rid, approve=True, note="")
        return rid

    def job_input(self, **overrides: object) -> JobInput:
        values: dict[str, object] = {
            "title": "Accounts Officer",
            "department_id": str(self.hr.org.departments["FIN"]),
            "location": str(self.branch),
            "employment_type": "Full-time",
            "work_pattern": "on_site",
            "openings": "1",
            "closing_date": None,
            "description": "## About the role\nMonth-end close and reconciliations.",
            "salary_min": "",
            "salary_max": "",
            "show_salary": False,
            "internal_only": False,
            "criteria": "Skills\nExperience",
        }
        values.update(overrides)
        return JobInput(**values)  # type: ignore[arg-type]

    def job(self, **overrides: object) -> uuid.UUID:
        rid = self.approved()
        return jobs.save(
            self.db, self.actor("Dayo"), None, self.job_input(**overrides), requisition_id=rid
        )


@pytest.fixture()
def rec(hr: Hr) -> Rec:  # noqa: F811
    db = hr.db
    ada = db.get(User, hr.org.users["Ada"])
    assert ada is not None
    hr.people.give(ada, "hr_manager")
    branch = Branch(code="IKJ", name="Ikeja")
    db.add(branch)
    officer = Position(
        title="Accounts Officer",
        department_id=hr.org.departments["FIN"],
        parent_id=hr.org.positions["Finance Manager"],
    )
    assistant = Position(
        title="HR Assistant",
        department_id=hr.org.departments["HR"],
        parent_id=hr.org.positions["Head of HR"],
    )
    db.add_all([officer, assistant])
    hr.org.changed()
    return Rec(hr, branch.id, officer.id, assistant.id)
