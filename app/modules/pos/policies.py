"""Point of sale permissions (ADR 0037). Stage 15a declares setup, the catalogue and the
supervisor's PIN; 15b selling and reading sales; the kitchen and the bot's API come with
their stages.
Branch limits come from the person's HR branch and are checked in the services."""

from app.authz.permissions import ORG_ONLY, Permission
from app.authz.sod import SodRule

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

SALE_CREATE = Permission(
    "pos.sale.create",
    "Sell at the till",
    "Open and close your own shift on a till at your branch, ring up sales, take payments, "
    "give receipts and add customers at the till.",
    scopes=ORG_ONLY,
)
REPORT_READ = Permission(
    "pos.report.read",
    "View POS sales and shifts",
    "See sales, shifts and their counts. Supervisors see their own branch.",
    scopes=ORG_ONLY,
)

ORDER_TAKE = Permission(
    "pos.order.take",
    "Take orders",
    "Open tabs at the tables of your branch, add rounds, send them to the kitchen and print "
    "the bill.",
    scopes=ORG_ONLY,
)
KITCHEN_USE = Permission(
    "pos.kitchen.use",
    "Use the kitchen screen",
    "See your branch's kitchen tickets and mark them preparing, ready and done.",
    scopes=ORG_ONLY,
)
SHORTFALL_RESOLVE = Permission(
    "pos.shortfall.resolve",
    "Resolve short stock",
    "Take out stock sold short once it's there, or dismiss a shortfall with a reason.",
    scopes=ORG_ONLY,
)

API_READ = Permission(
    "pos.api.read",
    "Read menus through the API",
    "For the restaurant bot: read branches with their hours, menus with prices, options "
    "and availability, and delivery zones.",
    scopes=ORG_ONLY,
)
API_ORDER = Permission(
    "pos.api.order",
    "Send orders through the API",
    "For the restaurant bot: send takeaway and delivery orders to a branch's incoming "
    "queue, and read their status.",
    scopes=ORG_ONLY,
)

PERMISSIONS = (
    CATALOGUE_MANAGE,
    SETTINGS_MANAGE,
    TILL_SUPERVISE,
    SALE_CREATE,
    REPORT_READ,
    ORDER_TAKE,
    KITCHEN_USE,
    SHORTFALL_RESOLVE,
    API_READ,
    API_ORDER,
)
SOD_RULES = (
    SodRule(
        key="pos.no_self_shift_approval",
        permission=TILL_SUPERVISE.key,
        conflict="creator_is_actor",
        message="Another supervisor accepts the count of your own shift.",
    ),
)
