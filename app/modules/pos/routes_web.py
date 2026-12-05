"""Point of sale web routes (ADR 0037), stage 15a: setup (tills, tenders, branches,
discount presets, accounts), a branch's POS settings, the products list and form, and
the supervisor's PIN. Routes translate forms and render; the services do the work."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.authz.declarations import requires, screen
from app.core import clock
from app.core.db import get_db
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.identity.schemas import Actor
from app.modules.pos import (
    bot,
    catalogue,
    common,
    delivery,
    loyalty,
    offline,
    pins,
    restaurant,
    setup,
)
from app.modules.pos.catalogue import BranchPriceInput, Filters, ProductInput
from app.modules.pos.models import DISCOUNT_BASES, DISCOUNT_SCOPES, TENDER_KINDS, Register, Tender
from app.modules.pos.setup import (
    BranchInput,
    DiscountInput,
    RegisterInput,
    SettingsInput,
    TenderInput,
)
from app.org import service as org
from app.sms import service as sms
from app.web.access import require_actor
from app.web.forms import all_fields, parse_day
from app.web.shell import build_shell
from app.web.templating import templates

router = APIRouter(include_in_schema=False)

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]
Fields = Annotated[dict[str, str], Depends(all_fields)]
DomainProblem = ValidationFailed | Conflict | PermissionDenied
TABS = ("tills", "tenders", "branches", "discounts", "accounts", "loyalty", "texts", "bot")
NOTICES = {
    "till": "Till saved.",
    "tender": "Tender saved.",
    "discount": "Discount saved.",
    "accounts": "Accounts and settings saved.",
    "branch": "Branch settings saved.",
    "closed": "Closed date added.",
    "reopened": "Closed date removed.",
    "product": "Product saved.",
    "section": "Section saved.",
    "pin": "Your PIN is saved. Use it on a cashier's till to approve.",
    "loyalty": "Loyalty settings saved.",
    "table": "Table saved.",
    "station": "Station saved.",
    "group": "Modifier group saved.",
    "accepted": "Sale recorded on the till's open shift, marked late.",
    "zone": "Delivery zone saved.",
    "bot": "The restaurant bot is set up. Create its key next.",
    "revoked": "Key revoked. The bot can't call with it any more.",
    "rejected": "Sale rejected. Nothing was recorded.",
}


async def form_lists(request: Request) -> dict[str, list[str]]:
    """Every value of fields that repeat (checkbox groups, barcodes)."""
    form = await request.form()
    out: dict[str, list[str]] = {}
    for key, value in form.multi_items():
        if isinstance(value, str):
            out.setdefault(key, []).append(value)
    return out


Lists = Annotated[dict[str, list[str]], Depends(form_lists)]


def _render(
    request: Request, template: str, context: dict[str, Any], status: int = 200
) -> HTMLResponse:
    return templates.TemplateResponse(request, template, context, status_code=status)


def _errors(exc: DomainProblem) -> dict[str, str]:
    return getattr(exc, "field_errors", None) or {"form": exc.message}


def _shell(db: Session, actor: Actor, section: str, *crumbs: str) -> Any:
    return build_shell(
        db,
        actor,
        active_module="pos",
        active_section=section,
        crumbs=["Point of sale", section, *crumbs],
    )


def _see_other(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _labels() -> dict[str, Any]:
    return {
        "kind_labels": common.KIND_LABELS,
        "tender_labels": common.TENDER_LABELS,
        "order_type_labels": common.ORDER_TYPE_LABELS,
        "vat_labels": common.VAT_LABELS,
        "basis_labels": common.DISCOUNT_BASIS_LABELS,
        "scope_labels": common.DISCOUNT_SCOPE_LABELS,
        "availability_labels": catalogue.AVAILABILITY_LABELS,
        "availability_tones": catalogue.AVAILABILITY_TONES,
    }


# ------------------------------------------------------------------ setup


def _setup_context(
    db: Session, actor: Actor, tab: str, *, drawer: str = "", edit: str = "", **extra: Any
) -> dict[str, Any]:
    common.require(db, actor, common.SETTINGS)
    row = common.settings(db)
    context: dict[str, Any] = {
        "shell": _shell(db, actor, "Setup"),
        "tab": tab if tab in TABS else "tills",
        "tabs": TABS,
        "registers": setup.registers(db),
        "tenders": setup.tenders(db),
        "branches": setup.branch_views(db),
        "discounts": setup.discounts(db),
        "summary": setup.account_summary(db),
        "texts": sms.recent(db) if tab == "texts" else [],
        "bot_account": bot.account(db, actor) if tab == "bot" else None,
        "new_key": None,
        "settings": row,
        "accounts": setup.accounts(db),
        "branch_choices": setup.branches(db),
        "warehouses": setup.warehouses(db),
        "cost_centres": org.cost_centre_choices(db),
        "tender_kinds": TENDER_KINDS,
        "discount_bases": DISCOUNT_BASES,
        "discount_scopes": DISCOUNT_SCOPES,
        "can_catalogue": common.can(db, actor, common.CATALOGUE),
        "drawer": drawer,
        "edit": edit,
        "values": {},
        "errors": {},
        "notice": None,
        "page_title": "POS setup",
        **_labels(),
    }
    context.update(extra)
    return context


def _drawer_values(db: Session, drawer: str, edit: str) -> dict[str, Any]:
    """A drawer's fields when it opens on an existing till or tender."""
    found = common.uuid_or_none(edit)
    if drawer == "till" and found:
        r = db.get(Register, found)
        if r is None:
            raise NotFound()
        return {
            "code": r.code,
            "name": r.name,
            "branch_id": str(r.branch_id),
            "warehouse_id": str(r.warehouse_id),
            "cost_centre_id": str(r.cost_centre_id or ""),
            "receipt_width": str(r.receipt_width),
            "is_active": "1" if r.is_active else "",
        }
    if drawer == "tender" and found:
        t = db.get(Tender, found)
        if t is None:
            raise NotFound()
        return {
            "name": t.name,
            "kind": t.kind,
            "account_id": str(t.account_id or ""),
            "allowed_offline": "1" if t.allowed_offline else "",
            "is_active": "1" if t.is_active else "",
        }
    if drawer == "till":
        return {"receipt_width": "80", "is_active": "1"}
    if drawer in ("tender", "discount"):
        return {"is_active": "1", "kind": "card", "basis": "percent", "scope": "sale"}
    return {}


@router.get("/pos/setup", response_class=HTMLResponse)
@requires("pos.settings.manage")
@screen("pos.setup")
def setup_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    tab: str = "tills",
    drawer: str = "",
    edit: str = "",
    notice: str = "",
) -> HTMLResponse:
    values = _drawer_values(db, drawer, edit)
    if drawer == "discount" and common.uuid_or_none(edit):
        d = next((x for x in setup.discounts(db) if x.id == common.uuid_or_none(edit)), None)
        if d is None:
            raise NotFound()
        values = {
            "name": d.name,
            "basis": d.basis,
            "value": f"{d.value.normalize():f}",
            "scope": d.scope,
            "is_active": "1" if d.is_active else "",
        }
    context = _setup_context(
        db, actor, tab, drawer=drawer, edit=edit, values=values, notice=NOTICES.get(notice)
    )
    return _render(request, "pos/setup.html", context)


def _setup_problem(
    request: Request,
    db: Session,
    actor: Actor,
    exc: DomainProblem,
    f: dict[str, str],
    *,
    tab: str,
    drawer: str,
    edit: str = "",
) -> HTMLResponse:
    context = _setup_context(
        db, actor, tab, drawer=drawer, edit=edit, values=f, errors=_errors(exc)
    )
    return _render(request, "pos/setup.html", context, 422)


@router.post("/pos/setup/tills", response_class=HTMLResponse)
@requires("pos.settings.manage")
@screen("pos.setup")
def save_till(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    edit = f.get("edit", "")
    data = RegisterInput(
        f.get("code", ""),
        f.get("name", ""),
        f.get("branch_id", ""),
        f.get("warehouse_id", ""),
        f.get("cost_centre_id", ""),
        f.get("receipt_width", ""),
        bool(f.get("is_active")),
    )
    try:
        with db.begin_nested():
            setup.save_register(db, actor, common.uuid_or_none(edit), data)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        return _setup_problem(request, db, actor, exc, f, tab="tills", drawer="till", edit=edit)
    return _see_other("/pos/setup?tab=tills&notice=till")


@router.post("/pos/setup/tenders", response_class=HTMLResponse)
@requires("pos.settings.manage")
@screen("pos.setup")
def save_tender(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    edit = f.get("edit", "")
    data = TenderInput(
        f.get("name", ""),
        f.get("kind", ""),
        f.get("account_id", ""),
        bool(f.get("allowed_offline")),
        bool(f.get("is_active")),
    )
    try:
        with db.begin_nested():
            setup.save_tender(db, actor, common.uuid_or_none(edit), data)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        return _setup_problem(request, db, actor, exc, f, tab="tenders", drawer="tender", edit=edit)
    return _see_other("/pos/setup?tab=tenders&notice=tender")


@router.post("/pos/setup/discounts", response_class=HTMLResponse)
@requires("pos.catalogue.manage")
@screen("pos.setup")
def save_discount(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    edit = f.get("edit", "")
    data = DiscountInput(
        f.get("name", ""),
        f.get("basis", ""),
        f.get("value", ""),
        f.get("scope", ""),
        bool(f.get("is_active")),
    )
    try:
        with db.begin_nested():
            setup.save_discount(db, actor, common.uuid_or_none(edit), data)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        return _setup_problem(
            request, db, actor, exc, f, tab="discounts", drawer="discount", edit=edit
        )
    return _see_other("/pos/setup?tab=discounts&notice=discount")


@router.post("/pos/setup/accounts", response_class=HTMLResponse)
@requires("pos.settings.manage")
@screen("pos.setup")
def save_accounts(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    data = SettingsInput(
        f.get("service_charge_account_id", ""),
        f.get("consumption_tax_account_id", ""),
        f.get("delivery_fee_account_id", ""),
        f.get("over_short_account_id", ""),
        f.get("receipt_footer", ""),
        f.get("pin_max_tries", ""),
        f.get("pin_lock_minutes", ""),
        f.get("offline_limit_hours", ""),
    )
    try:
        with db.begin_nested():
            setup.save_settings(db, actor, data)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        return _setup_problem(request, db, actor, exc, f, tab="accounts", drawer="")
    return _see_other("/pos/setup?tab=accounts&notice=accounts")


@router.post("/pos/setup/loyalty", response_class=HTMLResponse)
@requires("pos.settings.manage")
@screen("pos.setup")
def save_loyalty(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    data = loyalty.LoyaltyInput(
        bool(f.get("loyalty_on")),
        f.get("spend_per_point", ""),
        f.get("point_value", ""),
        f.get("expiry_months", ""),
    )
    try:
        with db.begin_nested():
            loyalty.save_settings(db, actor, data)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        return _setup_problem(request, db, actor, exc, f, tab="loyalty", drawer="")
    return _see_other("/pos/setup?tab=loyalty&notice=loyalty")


# ------------------------------------------------------------------ a branch


def _branch_context(
    db: Session, actor: Actor, branch_id: uuid.UUID, **extra: Any
) -> dict[str, Any]:
    common.require(db, actor, common.SETTINGS)
    view = setup.branch_view(db, branch_id)
    context: dict[str, Any] = {
        "shell": _shell(db, actor, "Setup", view.branch.name),
        "view": view,
        "cash_accounts": setup.cash_accounts(db),
        "charge_types": common.CHARGE_ORDER_TYPES,
        "tables": restaurant.tables(db, branch_id),
        "zones": delivery.zones(db, branch_id),
        "errors": {},
        "posted": None,
        "notice": None,
        "page_title": view.branch.name,
        **_labels(),
    }
    context.update(extra)
    return context


@router.get("/pos/setup/branches/{branch_id:uuid}", response_class=HTMLResponse)
@requires("pos.settings.manage")
@screen("pos.branch")
def branch_page(
    request: Request, db: Db, actor: CurrentActor, branch_id: uuid.UUID, notice: str = ""
) -> HTMLResponse:
    context = _branch_context(db, actor, branch_id, notice=NOTICES.get(notice))
    return _render(request, "pos/branch.html", context)


@router.post("/pos/setup/branches/{branch_id:uuid}", response_class=HTMLResponse)
@requires("pos.settings.manage")
@screen("pos.branch")
def save_branch(
    request: Request, db: Db, actor: CurrentActor, branch_id: uuid.UUID, f: Fields, lists: Lists
) -> Response:
    data = BranchInput(
        is_restaurant=bool(f.get("is_restaurant")),
        cash_account_id=f.get("cash_account_id", ""),
        hours=[
            (bool(f.get(f"open_{d}")), f.get(f"opens_{d}", ""), f.get(f"closes_{d}", ""))
            for d in range(7)
        ],
        service_charge_on=bool(f.get("service_charge_on")),
        service_charge_pct=f.get("service_charge_pct", ""),
        service_charge_types=lists.get("service_charge_types", []),
        consumption_tax_on=bool(f.get("consumption_tax_on")),
        consumption_tax_pct=f.get("consumption_tax_pct", ""),
        consumption_tax_types=lists.get("consumption_tax_types", []),
    )
    try:
        with db.begin_nested():
            setup.save_branch(db, actor, branch_id, data)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _branch_context(
            db, actor, branch_id, errors=_errors(exc), posted={"f": f, "lists": lists}
        )
        return _render(request, "pos/branch.html", context, 422)
    return _see_other(f"/pos/setup/branches/{branch_id}?notice=branch")


@router.post("/pos/setup/branches/{branch_id:uuid}/closed", response_class=HTMLResponse)
@requires("pos.settings.manage")
@screen("pos.branch")
def add_closed(
    request: Request, db: Db, actor: CurrentActor, branch_id: uuid.UUID, f: Fields
) -> Response:
    try:
        with db.begin_nested():
            setup.add_closed_date(
                db,
                actor,
                branch_id,
                day=parse_day(f.get("closed_day")),
                reason=f.get("closed_reason", ""),
            )
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _branch_context(db, actor, branch_id, errors=_errors(exc), closed_values=f)
        return _render(request, "pos/branch.html", context, 422)
    return _see_other(f"/pos/setup/branches/{branch_id}?notice=closed")


@router.post(
    "/pos/setup/branches/{branch_id:uuid}/closed/{closed_id:uuid}/remove",
    response_class=HTMLResponse,
)
@requires("pos.settings.manage")
@screen("pos.branch")
def remove_closed(
    db: Db, actor: CurrentActor, branch_id: uuid.UUID, closed_id: uuid.UUID
) -> Response:
    with db.begin_nested():
        setup.remove_closed_date(db, actor, branch_id, closed_id)
    return _see_other(f"/pos/setup/branches/{branch_id}?notice=reopened")


@router.post("/pos/setup/branches/{branch_id:uuid}/tables", response_class=HTMLResponse)
@requires("pos.catalogue.manage")
@screen("pos.branch")
def save_table(
    request: Request, db: Db, actor: CurrentActor, branch_id: uuid.UUID, f: Fields
) -> Response:
    data = restaurant.TableInput(
        name=f.get("table_name", ""),
        area=f.get("table_area", ""),
        seats=f.get("table_seats", ""),
        is_active=bool(f.get("is_active")),
    )
    try:
        with db.begin_nested():
            restaurant.save_table(
                db, actor, branch_id, common.uuid_or_none(f.get("table_id", "")), data
            )
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _branch_context(db, actor, branch_id, errors=_errors(exc), table_values=f)
        return _render(request, "pos/branch.html", context, 422)
    return _see_other(f"/pos/setup/branches/{branch_id}?notice=table#tables")


@router.post("/pos/setup/branches/{branch_id:uuid}/zones", response_class=HTMLResponse)
@requires("pos.catalogue.manage")
@screen("pos.branch")
def save_zone(
    request: Request, db: Db, actor: CurrentActor, branch_id: uuid.UUID, f: Fields
) -> Response:
    data = delivery.ZoneInput(
        name=f.get("zone_name", ""),
        areas=f.get("zone_areas", ""),
        fee=f.get("zone_fee", ""),
        minimum=f.get("zone_minimum", ""),
        is_active=bool(f.get("is_active")),
    )
    try:
        with db.begin_nested():
            delivery.save_zone(
                db, actor, branch_id, common.uuid_or_none(f.get("zone_id", "")), data
            )
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _branch_context(db, actor, branch_id, errors=_errors(exc), zone_values=f)
        return _render(request, "pos/branch.html", context, 422)
    return _see_other(f"/pos/setup/branches/{branch_id}?notice=zone#zones")


# ------------------------------------------------------------------ the restaurant bot


@router.post("/pos/setup/bot", response_class=HTMLResponse)
@requires("pos.settings.manage")
@screen("pos.setup")
def set_up_bot(db: Db, actor: CurrentActor) -> Response:
    with db.begin_nested():
        bot.set_up(db, actor)
    return _see_other("/pos/setup?tab=bot&notice=bot")


@router.post("/pos/setup/bot/key", response_class=HTMLResponse)
@requires("pos.settings.manage")
@screen("pos.setup")
def new_bot_key(request: Request, db: Db, actor: CurrentActor) -> Response:
    """A new key, shown on this response only (never stored in the clear)."""
    try:
        with db.begin_nested():
            raw = bot.new_key(db, actor)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        return _setup_problem(request, db, actor, exc, {}, tab="bot", drawer="")
    context = _setup_context(db, actor, "bot", new_key=raw)
    response = _render(request, "pos/setup.html", context)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/pos/setup/bot/keys/{key_id:uuid}/revoke", response_class=HTMLResponse)
@requires("pos.settings.manage")
@screen("pos.setup")
def revoke_bot_key(db: Db, actor: CurrentActor, key_id: uuid.UUID) -> Response:
    with db.begin_nested():
        bot.revoke_key(db, actor, key_id)
    return _see_other("/pos/setup?tab=bot&notice=revoked")


# ------------------------------------------------------------------ stations and modifiers

MODIFIER_SPARE = 3


def _group_rows(group: restaurant.GroupView | None) -> list[dict[str, str]]:
    rows = [
        {
            "id": str(m.id),
            "name": m.name,
            "price": f"{m.price:.2f}",
            "item_id": str(m.item_id or ""),
            "item_quantity": f"{m.item_quantity.normalize():f}" if m.item_quantity else "",
            "is_active": "1" if m.is_active else "",
        }
        for m in (group.modifiers if group else [])
    ]
    blank = {
        "id": "",
        "name": "",
        "price": "",
        "item_id": "",
        "item_quantity": "",
        "is_active": "1",
    }
    return rows + [dict(blank) for _ in range(MODIFIER_SPARE)]


def _posted_rows(f: dict[str, str]) -> list[dict[str, str]]:
    rows = []
    for i in range(80):
        if f"modifier_{i}_name" not in f:
            break
        rows.append(
            {
                "id": f.get(f"modifier_{i}_id", ""),
                "name": f.get(f"modifier_{i}_name", ""),
                "price": f.get(f"modifier_{i}_price", ""),
                "item_id": f.get(f"modifier_{i}_item", ""),
                "item_quantity": f.get(f"modifier_{i}_quantity", ""),
                "is_active": f.get(f"modifier_{i}_active", ""),
            }
        )
    return rows


def _modifiers_context(
    db: Session, actor: Actor, *, edit: str = "", **extra: Any
) -> dict[str, Any]:
    common.require(db, actor, common.CATALOGUE)
    all_groups = restaurant.groups(db)
    editing = next((g for g in all_groups if str(g.group.id) == edit), None)
    context: dict[str, Any] = {
        "shell": _shell(db, actor, "Products", "Kitchen and modifiers"),
        "stations": restaurant.stations(db),
        "groups": all_groups,
        "drawer": bool(edit),
        "editing": editing,
        "group_values": {
            "name": editing.group.name if editing else "",
            "min_choices": str(editing.group.min_choices) if editing else "0",
            "max_choices": str(editing.group.max_choices) if editing else "1",
            "is_active": "1" if (editing is None or editing.group.is_active) else "",
        },
        "rows": _group_rows(editing),
        "items": catalogue.stock_items(db),
        "errors": {},
        "values": {},
        "notice": None,
        "page_title": "Kitchen and modifiers",
    }
    context.update(extra)
    return context


@router.get("/pos/modifiers", response_class=HTMLResponse)
@requires("pos.catalogue.manage")
@screen("pos.modifiers")
def modifiers_page(
    request: Request, db: Db, actor: CurrentActor, edit: str = "", notice: str = ""
) -> HTMLResponse:
    context = _modifiers_context(db, actor, edit=edit, notice=NOTICES.get(notice))
    return _render(request, "pos/modifiers.html", context)


@router.post("/pos/stations", response_class=HTMLResponse)
@requires("pos.catalogue.manage")
@screen("pos.modifiers")
def save_station(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    try:
        with db.begin_nested():
            restaurant.save_station(
                db,
                actor,
                common.uuid_or_none(f.get("station_id", "")),
                name=f.get("station_name", ""),
                is_active=bool(f.get("is_active")),
            )
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _modifiers_context(db, actor, errors=_errors(exc), values=f)
        return _render(request, "pos/modifiers.html", context, 422)
    return _see_other("/pos/modifiers?notice=station")


@router.post("/pos/modifiers", response_class=HTMLResponse)
@requires("pos.catalogue.manage")
@screen("pos.modifiers")
def save_group(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    posted = _posted_rows(f)
    data = restaurant.GroupInput(
        name=f.get("group_name", ""),
        min_choices=f.get("min_choices", ""),
        max_choices=f.get("max_choices", ""),
        is_active=bool(f.get("is_active")),
        modifiers=[
            restaurant.ModifierInput(
                r["id"],
                r["name"],
                r["price"],
                r["item_id"],
                r["item_quantity"],
                bool(r["is_active"]),
            )
            for r in posted
        ],
    )
    group_id = f.get("group_id", "")
    try:
        with db.begin_nested():
            restaurant.save_group(db, actor, common.uuid_or_none(group_id), data)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _modifiers_context(
            db,
            actor,
            edit=group_id or "new",
            errors=_errors(exc),
            group_values={
                "name": data.name,
                "min_choices": data.min_choices,
                "max_choices": data.max_choices,
                "is_active": "1" if data.is_active else "",
            },
            rows=posted,
        )
        return _render(request, "pos/modifiers.html", context, 422)
    return _see_other("/pos/modifiers?notice=group")


# ------------------------------------------------------------------ late offline sales


def _late_context(
    db: Session, actor: Actor, status: str, branch: str, open_id: str, **extra: Any
) -> dict[str, Any]:
    rows, summary = offline.held(db, actor, status=status, branch_id=common.uuid_or_none(branch))
    context: dict[str, Any] = {
        "shell": _shell(db, actor, "Late offline sales"),
        "rows": rows,
        "summary": summary,
        "status": status,
        "branch_id": common.uuid_or_none(branch),
        "branches": [(b.id, b.name) for b in setup.branches(db)],
        "opened": next((r for r in rows if str(r.held.id) == open_id), None),
        "status_labels": offline.STATUS_LABELS,
        "status_tones": offline.STATUS_TONES,
        "limit": common.settings(db).offline_limit_hours,
        "errors": {},
        "values": {},
        "notice": None,
        "page_title": "Late offline sales",
    }
    context.update(extra)
    return context


@router.get("/pos/offline", response_class=HTMLResponse)
@requires("pos.settings.manage")
@screen("pos.offline_sales")
def late_sales_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    status: str = "waiting",
    branch: str = "",
    open: str = "",
    notice: str = "",
) -> HTMLResponse:
    context = _late_context(db, actor, status, branch, open, notice=NOTICES.get(notice))
    return _render(request, "pos/offline_sales.html", context)


@router.post("/pos/offline/{held_id:uuid}/{action}", response_class=HTMLResponse)
@requires("pos.settings.manage")
@screen("pos.offline_sales")
def decide_late_sale(
    request: Request, db: Db, actor: CurrentActor, held_id: uuid.UUID, action: str, f: Fields
) -> Response:
    if action not in ("accept", "reject"):
        raise NotFound()
    try:
        with db.begin_nested():
            if action == "accept":
                offline.accept(db, actor, held_id, reason=f.get("reason", ""))
            else:
                offline.reject(db, actor, held_id, reason=f.get("reason", ""))
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _late_context(
            db, actor, "waiting", "", str(held_id), errors=_errors(exc), values=f
        )
        return _render(request, "pos/offline_sales.html", context, 422)
    return _see_other(f"/pos/offline?notice={'accepted' if action == 'accept' else 'rejected'}")


# ------------------------------------------------------------------ products


def _filters(
    q: str, section: str, kind: str, branch: str, availability: str, inactive: str
) -> Filters:
    return Filters(
        q=q,
        section_id=common.uuid_or_none(section),
        kind=kind,
        branch_id=common.uuid_or_none(branch),
        availability=availability if availability in catalogue.AVAILABILITY_LABELS else "",
        show_inactive=bool(inactive),
    )


def _products_context(db: Session, actor: Actor, filters: Filters, **extra: Any) -> dict[str, Any]:
    branches = setup.branches(db)
    if filters.branch_id is None and branches:
        filters = Filters(
            filters.q,
            filters.section_id,
            filters.kind,
            branches[0].id,
            filters.availability,
            filters.show_inactive,
        )
    rows = catalogue.products(db, actor, filters, today=clock.today())
    branch = next((b for b in branches if b.id == filters.branch_id), None)
    context: dict[str, Any] = {
        "shell": _shell(db, actor, "Products"),
        "rows": rows,
        "filters": filters,
        "sections": catalogue.sections(db),
        "total": catalogue.product_count(db),
        "branches": branches,
        "branch": branch,
        "section_open": False,
        "errors": {},
        "values": {},
        "notice": None,
        "page_title": "Products",
        **_labels(),
    }
    context.update(extra)
    return context


@router.get("/pos/products", response_class=HTMLResponse)
@requires("pos.catalogue.manage")
@screen("pos.products")
def products_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    q: str = "",
    section: str = "",
    kind: str = "",
    branch: str = "",
    availability: str = "",
    inactive: str = "",
    sections: str = "",
    notice: str = "",
) -> HTMLResponse:
    filters = _filters(q, section, kind, branch, availability, inactive)
    context = _products_context(
        db, actor, filters, section_open=bool(sections), notice=NOTICES.get(notice)
    )
    return _render(request, "pos/products.html", context)


@router.post("/pos/sections", response_class=HTMLResponse)
@requires("pos.catalogue.manage")
@screen("pos.products")
def save_section(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    try:
        with db.begin_nested():
            catalogue.save_section(
                db,
                actor,
                common.uuid_or_none(f.get("section_id", "")),
                name=f.get("section_name", ""),
                is_active=bool(f.get("is_active")),
            )
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _products_context(
            db,
            actor,
            Filters(),
            section_open=True,
            errors=_errors(exc),
            values=f,
        )
        return _render(request, "pos/products.html", context, 422)
    return _see_other("/pos/products?sections=1&notice=section")


def _product_values(view: catalogue.ProductView | None) -> dict[str, Any]:
    if view is None:
        return {"kind": "stock", "vat_code": "standard", "is_active": "1"}
    p = view.product
    return {
        "kind": p.kind,
        "item_id": str(p.item_id or ""),
        "name": p.name,
        "code": p.code,
        "section_id": str(p.section_id or ""),
        "price": f"{p.price:.2f}",
        "vat_code": p.vat_code,
        "income_account_id": str(p.income_account_id),
        "is_active": "1" if p.is_active else "",
        "station_id": str(p.station_id or ""),
        **{f"recipe_item_{i}": str(item) for i, (item, _) in enumerate(view.recipe)},
        **{f"recipe_quantity_{i}": f"{q.normalize():f}" for i, (_, q) in enumerate(view.recipe)},
    }


RECIPE_SPARE = 3  # empty ingredient rows under the recipe


def _recipe_rows(values: dict[str, Any]) -> list[tuple[str, str]]:
    filled = [
        (str(values.get(f"recipe_item_{i}", "")), str(values.get(f"recipe_quantity_{i}", "")))
        for i in range(60)
        if values.get(f"recipe_item_{i}") or values.get(f"recipe_quantity_{i}")
    ]
    return filled + [("", "")] * RECIPE_SPARE


def _product_context(
    db: Session,
    actor: Actor,
    view: catalogue.ProductView | None,
    *,
    values: dict[str, Any] | None = None,
    barcodes: list[str] | None = None,
    branch_rows: list[catalogue.BranchPriceView] | None = None,
    chosen_groups: list[str] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    common.require(db, actor, common.CATALOGUE)
    title = f"Edit {view.product.name}" if view else "Add product"
    shown = values if values is not None else _product_values(view)
    today = clock.today()
    vat = net = None
    price = common.parse_money(str(shown.get("price", "")), "price", {}, blank=True)
    if price is not None and shown.get("vat_code") in common.VAT_LABELS:
        vat, net = catalogue.vat_preview(db, price, str(shown["vat_code"]), today)
    items = catalogue.stock_items(db)
    on_hand = {i.id: catalogue.on_hand_label(db, i.id) for i in items}
    context: dict[str, Any] = {
        "shell": _shell(db, actor, "Products", title),
        "view": view,
        "values": shown,
        "barcodes": barcodes if barcodes is not None else (view.barcodes if view else []),
        "branch_rows": branch_rows
        if branch_rows is not None
        else (view.branches if view else catalogue.branch_rows(db)),
        "items": items,
        "on_hand": on_hand,
        "sections": catalogue.sections(db, active_only=True),
        "income_accounts": catalogue.income_accounts(db),
        "kinds": catalogue.KINDS_NOW,
        "recipe_rows": _recipe_rows(shown),
        "stations": restaurant.stations(db, active_only=True),
        "modifier_groups": restaurant.groups(db, active_only=True),
        "chosen_groups": chosen_groups
        if chosen_groups is not None
        else ([str(g) for g in view.group_ids] if view else []),
        "vat_options": [(c, catalogue.vat_label(db, c, today)) for c in common.VAT_LABELS],
        "preview": (price, vat, net) if vat is not None else None,
        "errors": {},
        "page_title": title,
        **_labels(),
    }
    context.update(extra)
    return context


def _product_input(f: dict[str, str], lists: dict[str, list[str]]) -> ProductInput:
    branches = [
        BranchPriceInput(
            key.removeprefix("branch_price_"),
            value,
            bool(f.get(f"branch_available_{key.removeprefix('branch_price_')}")),
        )
        for key, value in f.items()
        if key.startswith("branch_price_")
    ]
    return ProductInput(
        kind=f.get("kind", ""),
        item_id=f.get("item_id", ""),
        name=f.get("name", ""),
        code=f.get("code", ""),
        section_id=f.get("section_id", ""),
        price=f.get("price", ""),
        vat_code=f.get("vat_code", ""),
        income_account_id=f.get("income_account_id", ""),
        barcodes=[*lists.get("barcode", []), f.get("new_barcode", "")],
        branches=branches,
        is_active=bool(f.get("is_active")),
        menu=restaurant.MenuInput(
            station_id=f.get("station_id", ""),
            recipe=[
                restaurant.RecipeInput(
                    f.get(f"recipe_item_{i}", ""), f.get(f"recipe_quantity_{i}", "")
                )
                for i in range(60)
                if f"recipe_item_{i}" in f
            ],
            group_ids=lists.get("group_id", []),
        ),
    )


def _posted_branch_rows(db: Session, data: ProductInput) -> list[catalogue.BranchPriceView]:
    posted = {b.branch_id: b for b in data.branches}
    rows = []
    for b in setup.branches(db):
        entry = posted.get(str(b.id))
        rows.append(
            catalogue.BranchPriceView(
                b.id,
                b.name,
                common.parse_money(entry.price, "x", {}, blank=True) if entry else None,
                entry.is_available if entry else True,
            )
        )
    return rows


@router.get("/pos/products/new", response_class=HTMLResponse)
@requires("pos.catalogue.manage")
@screen("pos.product_form")
def new_product(request: Request, db: Db, actor: CurrentActor) -> HTMLResponse:
    return _render(request, "pos/product_form.html", _product_context(db, actor, None))


@router.get("/pos/products/{product_id:uuid}", response_class=HTMLResponse)
@requires("pos.catalogue.manage")
@screen("pos.product_form")
def edit_product(
    request: Request, db: Db, actor: CurrentActor, product_id: uuid.UUID
) -> HTMLResponse:
    view = catalogue.get_product(db, actor, product_id)
    return _render(request, "pos/product_form.html", _product_context(db, actor, view))


def _save_product(
    request: Request,
    db: Session,
    actor: Actor,
    product_id: uuid.UUID | None,
    f: dict[str, str],
    lists: dict[str, list[str]],
) -> Response:
    data = _product_input(f, lists)
    try:
        with db.begin_nested():
            catalogue.save_product(db, actor, product_id, data)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        view = catalogue.get_product(db, actor, product_id) if product_id else None
        context = _product_context(
            db,
            actor,
            view,
            values=f,
            barcodes=[b.strip() for b in data.barcodes if b.strip()],
            branch_rows=_posted_branch_rows(db, data),
            chosen_groups=data.menu.group_ids,
            errors=_errors(exc),
        )
        return _render(request, "pos/product_form.html", context, 422)
    return _see_other("/pos/products?notice=product")


@router.post("/pos/products/new", response_class=HTMLResponse)
@requires("pos.catalogue.manage")
@screen("pos.product_form")
def create_product(
    request: Request, db: Db, actor: CurrentActor, f: Fields, lists: Lists
) -> Response:
    return _save_product(request, db, actor, None, f, lists)


@router.post("/pos/products/{product_id:uuid}", response_class=HTMLResponse)
@requires("pos.catalogue.manage")
@screen("pos.product_form")
def update_product(
    request: Request, db: Db, actor: CurrentActor, product_id: uuid.UUID, f: Fields, lists: Lists
) -> Response:
    return _save_product(request, db, actor, product_id, f, lists)


# ------------------------------------------------------------------ my PIN


def _pin_context(db: Session, actor: Actor, **extra: Any) -> dict[str, Any]:
    context: dict[str, Any] = {
        "shell": _shell(db, actor, "My supervisor PIN"),
        "status": pins.status(db, actor),
        "settings": common.settings(db),
        "errors": {},
        "notice": None,
        "page_title": "My supervisor PIN",
    }
    context.update(extra)
    return context


@router.get("/pos/pin", response_class=HTMLResponse)
@requires("pos.till.supervise")
@screen("pos.pin")
def pin_page(request: Request, db: Db, actor: CurrentActor, notice: str = "") -> HTMLResponse:
    return _render(request, "pos/pin.html", _pin_context(db, actor, notice=NOTICES.get(notice)))


@router.post("/pos/pin", response_class=HTMLResponse)
@requires("pos.till.supervise")
@screen("pos.pin")
def save_pin(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    try:
        with db.begin_nested():
            pins.set_pin(db, actor, pin=f.get("pin", ""), again=f.get("pin_again", ""))
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        return _render(request, "pos/pin.html", _pin_context(db, actor, errors=_errors(exc)), 422)
    return _see_other("/pos/pin?notice=pin")
