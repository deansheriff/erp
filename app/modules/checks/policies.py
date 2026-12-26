"""Checks permissions (ADR 0043). A warning never blocks anything, so reviewing one only
records what was decided about it."""

from app.authz.permissions import ORG_ONLY, Permission

MONEY = Permission(
    "checks.money.review",
    "Review money warnings",
    "See and clear warnings about bills, suppliers' bank details, expenses, journals, "
    "cash and customers, and get the morning message. Nobody clears a warning about their "
    "own entry.",
    scopes=ORG_ONLY,
)
STOCK = Permission(
    "checks.stock.review",
    "Review stock warnings",
    "See and clear warnings about stock that will run out before more can arrive, and get "
    "the morning message.",
    scopes=ORG_ONLY,
)
SETTINGS = Permission(
    "checks.settings.manage",
    "Manage checks",
    "Turn checks on or off, and change the numbers they use.",
    sensitive=True,
    scopes=ORG_ONLY,
)

PERMISSIONS = (MONEY, STOCK, SETTINGS)
SOD_RULES = ()
