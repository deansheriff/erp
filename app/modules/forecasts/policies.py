"""Forecast permissions (ADR 0043, 20b). A forecast only reads other modules' records."""

from app.authz.permissions import ORG_ONLY, Permission

STOCK = Permission(
    "forecasts.stock.read",
    "See the reorder page",
    "See which items will run out before more can arrive, and how many to order. Starting a "
    "requisition from it also needs the permission to raise purchase requisitions.",
    scopes=ORG_ONLY,
)
CASH = Permission(
    "forecasts.cash.read",
    "See the cash forecast",
    "See the next 13 weeks of money in and out, which includes payroll totals.",
    sensitive=True,
    scopes=ORG_ONLY,
)

PERMISSIONS = (STOCK, CASH)
SOD_RULES = ()
