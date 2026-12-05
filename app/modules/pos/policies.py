"""Point of sale permissions (ADR 0037). Stage 15a declares setup, the catalogue and the
supervisor's PIN; selling, the kitchen, reports and the bot's API come with their stages.
Branch limits come from the person's HR branch and are checked in the services."""

from app.authz.permissions import ORG_ONLY, Permission

CATALOGUE_MANAGE = Permission(
    "pos.catalogue.manage",
    "Manage products and menus",
    "Add and change products, sections, prices per branch, availability, barcodes and "
    "discount presets.",
    scopes=ORG_ONLY,
)
SETTINGS_MANAGE = Permission(
    "pos.settings.manage",
    "Manage POS settings",
    "Tills, tenders and the accounts they post to, branch POS settings and opening hours, "
    "and the PIN lock. Works at any branch.",
    scopes=ORG_ONLY,
)
TILL_SUPERVISE = Permission(
    "pos.till.supervise",
    "Supervise tills",
    "Set a supervisor PIN and approve discounts, price overrides, voids, refunds and shift "
    "counts with it, never for your own sales.",
    scopes=ORG_ONLY,
)

PERMISSIONS = (CATALOGUE_MANAGE, SETTINGS_MANAGE, TILL_SUPERVISE)
SOD_RULES = ()
