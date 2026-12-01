"""The sidebar's Settings page lists only the settings pages the person may open."""

import pytest
from fastapi.testclient import TestClient

from tests.web.test_finance_screens import admin  # noqa: F401  (fixture)
from tests.web.test_hr_screens import _add_and_invite

pytestmark = pytest.mark.db


def test_super_admin_sees_account_administration_and_module_settings(
    admin: TestClient,  # noqa: F811
) -> None:
    r = admin.get("/settings")
    assert r.status_code == 200
    for text in (
        'href="/me/security"',
        'href="/admin/users"',
        'href="/admin/mail"',
        'href="/fleet/settings"',
        'href="/assistant/settings"',
    ):
        assert text in r.text
    assert 'href="/settings"' in r.text  # the sidebar link now lands here
    assert 'href="/help"' not in r.text


def test_an_employee_sees_only_their_own_account(admin: TestClient) -> None:  # noqa: F811
    _, employee = _add_and_invite(admin)
    r = employee.get("/settings")
    assert r.status_code == 200
    assert 'href="/me/security"' in r.text
    assert "Administration" not in r.text
    assert 'href="/admin/users"' not in r.text
    assert 'href="/fleet/settings"' not in r.text
