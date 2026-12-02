"""Announcement fixtures: the HR fixture organisation (tests/hr). Chi is HR Manager, so
she posts to the whole organisation; `department_poster` gives Bola (Head of Finance)
posting for his own departments only."""

from datetime import timedelta

import pytest

from app.authz import engine
from app.authz.models import Role, RoleAssignment, RoleGrant
from app.core import clock
from app.identity.models import User
from tests.authz.conftest import People, people  # noqa: F401  (re-exported fixtures)
from tests.files.conftest import scanner  # noqa: F401
from tests.hr.conftest import Hr, hr  # noqa: F401
from tests.org.conftest import Org, org  # noqa: F401


def department_poster(hr: Hr, who: str) -> None:  # noqa: F811  (not the fixture)
    role = Role(name="Department announcements", description="test fixture")
    hr.db.add(role)
    hr.db.flush()
    hr.db.add(
        RoleGrant(
            role_id=role.id, permission_key="announcements.announcement.post", scope="department"
        )
    )
    user = hr.db.get(User, hr.org.users[who])
    assert user is not None
    hr.db.add(
        RoleAssignment(
            user_id=user.id,
            role_id=role.id,
            valid_from=clock.now() - timedelta(minutes=1),
            reason="test fixture",
        )
    )
    hr.db.flush()
    engine.bump_version(hr.db)


@pytest.fixture()
def staff(hr: Hr) -> Hr:  # noqa: F811
    return hr
