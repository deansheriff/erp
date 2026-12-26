"""Checks fixtures: the finance staff (Ada and Bola are Finance Managers, Chi an officer)
and the expense team, with checks turned on. Dates and times are set on the rows, because
a test's transaction gives every record the same time."""

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import pytest

from app.core import clock
from app.modules.checks import common
from tests.authz.conftest import People, people  # noqa: F401  (re-exported fixtures)
from tests.expenses.conftest import Team, team  # noqa: F401
from tests.files.conftest import scanner  # noqa: F401
from tests.finance.conftest import Finance, finance  # noqa: F401
from tests.hr.conftest import Hr, hr  # noqa: F401
from tests.leave.conftest import staff  # noqa: F401
from tests.org.conftest import Org, org  # noqa: F401


def turn_on(db: Any, days_ago: int = 1, *, forecasts: bool = False) -> None:
    """The money checks, and the ones on the forecasts when asked for: these staff have no
    cash, so any bill would warn that it's running out."""
    row = common.settings(db)
    for check in (common.STOCK, common.CASH, common.LATE, common.LIMIT, common.OVER, common.FINISH):
        setattr(row, f"{check}_on", forecasts)
    row.enabled, row.since = True, clock.now() - timedelta(days=days_ago)
    row.message_on = None
    db.flush()


@pytest.fixture()
def at(monkeypatch: pytest.MonkeyPatch) -> Callable[[datetime], None]:
    """Set the clock."""

    def move(moment: datetime) -> None:
        monkeypatch.setattr(clock, "now", lambda: moment)

    return move
