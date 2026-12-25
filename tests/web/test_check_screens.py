"""Checks through the browser's eyes (stage 20a, ADR 0043): turning them on, the list, one
warning from open to decided and back, Explain, and the notice on the bill."""

import html
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.core.db import session_scope
from app.modules.assistant import providers
from app.modules.checks import tasks
from app.modules.checks.models import Warning
from app.modules.finance.models import Bill, Supplier, WhtType
from tests.assistant.conftest import FakeProvider
from tests.web.test_agent_screens import _turn_on
from tests.web.test_finance_ap_screens import _id, _lines
from tests.web.test_finance_screens import _account, admin  # noqa: F401  (fixture)
from tests.web.test_hr_screens import _post

pytestmark = pytest.mark.db
ON = {
    **dict.fromkeys(("enabled", "bill_on", "bank_on", "round_on", "repeat_on", "hours_on"), "on"),
    "bill_days": "30",
    "bank_days": "14",
    "round_from": "20,000",
    "round_step": "5,000",
    "hours_from": "22:00",
    "hours_to": "06:00",
    "message_at": "08:00",
}


@pytest.fixture()
def fake() -> Iterator[FakeProvider]:
    found = FakeProvider()
    found.reply = lambda *_: providers.Reply({"explanation": "Compare both invoices first."}, 9, 9)
    providers.set_provider(found)
    try:
        yield found
    finally:
        providers.set_provider(None)


def _page(client: TestClient, url: str, status: int = 200) -> str:
    r = client.get(url)
    assert r.status_code == status, url
    return html.unescape(r.text)


def test_a_warning_from_found_to_decided(admin: TestClient, fake: FakeProvider) -> None:  # noqa: F811
    assert "Checks are off" in _page(admin, "/checks")
    assert "Checks are off" in _page(admin, "/checks/settings")
    r: Any = _post(admin, "/checks/settings", **{**ON, "bill_days": "x"})
    assert r.status_code == 422 and "Enter 1 to 365 days." in r.text
    r = _post(admin, "/checks/settings", **ON)
    assert "Checks are on." in r.text and "Records made since" in r.text
    assert "Nothing to check" in _page(admin, "/checks")

    _post(admin, "/finance/periods/years", year="2026")
    _post(admin, "/finance/suppliers", name="Bello Foods Ltd", kind="company")
    supplier = _id(Supplier, name="Bello Foods Ltd")
    for reference in ("INV-1", "INV-2"):
        r = _post(
            admin,
            "/finance/bills",
            kind="bill",
            supplier_id=supplier,
            supplier_reference=reference,
            bill_date="2026-09-15",
            wht_type_id=_id(WhtType, key="supply_of_goods"),
            order_line_id=[""],
            **_lines(_account("6300"), "10000"),
        )
        assert r.status_code == 200, html.unescape(r.text)
    tasks.quick_look()
    page = _page(admin, "/checks")
    assert "Likely duplicate bill" in page and "Draft bill, Bello Foods Ltd" in page
    assert "1 warning" in page and "Draft bill, Bello" not in _page(admin, "/checks?q=nothing")
    with session_scope() as db:
        w = db.scalars(select(Warning)).one()
        warning, bill = f"/checks/{w.id}", w.key.split(":")[1]

    notice = _page(admin, f"/finance/bills/{bill}")
    assert "Same supplier and total as" in notice and f'href="{warning}"' in notice
    # The administrator entered this bill, so someone else must decide it.
    page = _page(admin, warning)
    assert "someone else must decide it" in page and 'name="decision"' not in page
    r = _post(admin, f"{warning}/decide", decision="fine", note="Two deliveries.")
    assert r.status_code == 422
    with session_scope() as db:
        db.execute(update(Bill).values(created_by=None))
    tasks.full_look()

    assert 'action="/checks' in _page(admin, warning) and "/explain" not in _page(admin, warning)
    _turn_on(admin, ("business_records",))
    assert f'action="{warning}/explain"' in _page(admin, warning) and fake.calls == []
    r = _post(admin, f"{warning}/explain")
    page = html.unescape(r.text)
    assert "Compare both invoices first." in page and "Written by AI" in page
    assert "Warning explained" in _page(admin, "/assistant/history")

    r = _post(admin, f"{warning}/decide", decision="fine", note="")
    assert r.status_code == 422 and "Say why it's fine." in html.unescape(r.text)
    r = _post(admin, f"{warning}/decide", decision="fine", note="Two deliveries.")
    page = html.unescape(r.text)
    assert "Marked as fine." in page and "Two deliveries." in page and "Reopen" in page
    assert "Draft bill, Bello Foods Ltd" in _page(admin, "/checks?tab=fine")
    assert "Same supplier and total as" not in _page(admin, f"/finance/bills/{bill}")
    assert "Reopened." in _post(admin, f"{warning}/reopen").text  # type: ignore[attr-defined]
    assert _post(admin, f"{warning}/nothing").status_code == 404  # type: ignore[attr-defined]
