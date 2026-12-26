"""Forecast fixtures. Every test runs on Wednesday 9 December 2026, so its weeks start on
Monday 7 December. The clock is set before any other fixture, so roles start then too."""

from collections.abc import Iterator
from datetime import UTC, date, datetime

import pytest

from app.core import clock
from tests.authz.conftest import People, people  # noqa: F401  (re-exported fixtures)
from tests.expenses.conftest import Team, team  # noqa: F401
from tests.files.conftest import scanner  # noqa: F401
from tests.finance.conftest import Finance, finance  # noqa: F401
from tests.hr.conftest import Hr, hr  # noqa: F401
from tests.inventory.conftest import Stock, stock  # noqa: F401
from tests.leave.conftest import staff  # noqa: F401
from tests.org.conftest import Org, org  # noqa: F401
from tests.payroll.conftest import Payroll, payroll  # noqa: F401
from tests.pos.conftest import Counter, Shop, counter, shop  # noqa: F401
from tests.procurement.conftest import Buying, buying  # noqa: F401
from tests.projects.conftest import Work, work  # noqa: F401

TODAY = date(2026, 12, 9)


@pytest.fixture(autouse=True)
def wednesday(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 12, 9, 11, tzinfo=UTC))
    yield
