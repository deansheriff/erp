"""The restaurant bot's API (ADR 0037, stage 15f), under `/api/v1/pos`, called with the
bot's API key. It reads branches, menus and delivery zones, sends orders to a branch's
incoming queue and reads their status. The bot service does the work; errors come back
as the app's usual JSON problems (422 for what to fix, 409 when the branch is closed)."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.authz.declarations import requires
from app.core.db import get_db
from app.identity.schemas import Actor
from app.modules.pos import bot
from app.web.access import require_actor

api = APIRouter(prefix="/api/v1/pos", tags=["pos"])

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]


async def json_body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


Json = Annotated[dict[str, Any], Depends(json_body)]


@api.get("/branches")
@requires("pos.api.read")
def branches(db: Db, actor: CurrentActor) -> dict[str, Any]:
    """Branches with their weekly hours, closed dates ahead and whether they're open now."""
    return {"branches": bot.branches(db, actor)}


@api.get("/branches/{branch_id:uuid}/menu")
@requires("pos.api.read")
def menu(db: Db, actor: CurrentActor, branch_id: uuid.UUID) -> dict[str, Any]:
    """Sections, products at the branch's price (VAT included) with availability, and
    option groups."""
    return bot.menu(db, actor, branch_id)


@api.get("/branches/{branch_id:uuid}/zones")
@requires("pos.api.read")
def zones(db: Db, actor: CurrentActor, branch_id: uuid.UUID) -> dict[str, Any]:
    """Delivery zones with their fee and minimum order."""
    return {"zones": bot.zones(db, actor, branch_id)}


@api.post("/orders")
@requires("pos.api.order")
def send_order(db: Db, actor: CurrentActor, body: Json) -> JSONResponse:
    """An order for a branch's incoming queue: `id` (the bot's, for resends), `branch_id`,
    `type` (takeaway or delivery, with `zone_id` and `address`), `customer_name`, `phone`,
    `lines` ([{product_id, quantity, modifiers, note}]), `payment` (collection, transfer or
    online, with `payment_ref`). Sending the same id again returns the first."""
    with db.begin_nested():
        sent = bot.send(db, actor, body)
    q = sent.quote
    return JSONResponse(
        {
            **bot.describe(db, sent.order),
            "goods": f"{q.goods:.2f}" if not sent.repeated else None,
            "service_charge": f"{q.charges.service_charge:.2f}" if not sent.repeated else None,
            "consumption_tax": f"{q.charges.consumption_tax:.2f}" if not sent.repeated else None,
            "delivery_fee": f"{q.fee.fee:.2f}" if not sent.repeated else None,
        },
        status_code=200 if sent.repeated else 201,
    )


@api.get("/orders/{ref}")
@requires("pos.api.order")
def order_status(db: Db, actor: CurrentActor, ref: str) -> dict[str, Any]:
    """An order's status: incoming, accepted, rejected (with the reason), preparing,
    ready, completed or cancelled."""
    return bot.order_status(db, actor, ref)
