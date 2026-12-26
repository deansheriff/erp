"""Stage 20b (ADR 0043): what the reorder page lists, how many it suggests, and the draft
requisition it starts."""

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.errors import PermissionDenied, ValidationFailed
from app.modules.checks import common as checks_common
from app.modules.checks import outlook
from app.modules.finance import purchasing
from app.modules.finance import service as finance_service
from app.modules.finance.sales import LineInput
from app.modules.forecasts import common, stock
from app.modules.inventory import documents, items
from app.modules.inventory.documents import DocumentInput
from app.modules.inventory.documents import LineInput as StockInput
from app.modules.inventory.models import Item
from app.modules.procurement.models import Requisition, RequisitionLine
from tests.forecasts.conftest import TODAY
from tests.procurement.conftest import Buying

pytestmark = pytest.mark.db
D = Decimal


def _move(
    b: Buying, kind: str, quantity: str, day: date, *, place: uuid.UUID | None = None
) -> None:
    link = finance_service.link()
    source = finance_service.StockSource(kind, "test", uuid.uuid4(), "T-1", day, None)
    line = finance_service.StockLine("line_0", b.rice, place or b.main, D(quantity))
    if kind in ("receipt", "sale_return"):
        link.move_in(b.db, source, line, D(quantity) * 1000)
    else:
        link.move_out(b.db, source, line)


def _order(b: Buying, quantity: str, day: date, *, price: str = "1200") -> uuid.UUID:
    supplier = b.suppliers["Kano Grains Ltd"]
    account = str(b.account("6400").id)
    line = LineInput("Rice", account, "", quantity, price, "standard", str(b.rice), str(b.main))
    data = purchasing.OrderInput(str(supplier), day, None, "", "", [line])
    order = purchasing.save_order(b.db, b.actor("Gbenga"), None, data)
    purchasing.approve_order(b.db, b.actor("Bola"), order)
    return order


def _used_up(b: Buying) -> None:
    """200 in, 185 out over the last 90 days: 15 left, about 2 a day."""
    _move(b, "receipt", "200", date(2026, 9, 1))
    _move(b, "sale", "100", date(2026, 11, 20))
    _move(b, "issue", "90", date(2026, 12, 2))
    _move(b, "sale_return", "5", date(2026, 12, 3))


def test_an_item_that_wont_last_is_listed_with_how_many_to_order(buying: Buying) -> None:
    _used_up(buying)
    (row,) = stock.rows(buying.db)
    assert (row.name, row.on_hand) == ("Rice 50kg bag", D(15))
    assert row.use == D(185) / 90 and row.days_left == 7
    assert row.runs_out == TODAY + timedelta(days=7)
    assert (row.delivery, row.delivery_known, row.high) == (14, False, True)
    # 14 days to arrive, 7 spare and 30 more, less the 15 in stock: 89.8, so 90.
    assert row.quantity == 90 and row.price == D(1000) and row.cost == D(90_000)


def test_what_is_on_order_counts_and_delivery_time_is_learnt(buying: Buying) -> None:
    _used_up(buying)
    old = _order(buying, "10", date(2026, 11, 1))
    line = purchasing.order_lines(buying.db, old)[0]
    purchasing.receive(
        buying.db,
        buying.actor("Gbenga"),
        old,
        received_on=date(2026, 11, 6),
        delivery_note="",
        note="",
        quantities={str(line.id): "10"},
    )
    _order(buying, "8", date(2026, 12, 8))
    # 25 in stock and 8 coming last 16 days. Delivery takes 5 here, plus 7 spare: enough.
    assert stock.rows(buying.db) == []
    item = buying.db.get(Item, buying.rice)
    assert item is not None
    item.reorder_level = D(40)
    buying.db.flush()
    (row,) = stock.rows(buying.db)
    assert row.price == D(1200) and not row.high
    assert row.on_order == 8 and row.delivery == 5 and row.delivery_known


def test_enough_stock_is_left_alone_and_the_reorder_level_still_counts(buying: Buying) -> None:
    db = buying.db
    _move(buying, "receipt", "30", TODAY - timedelta(days=5))
    _move(buying, "sale", "20", TODAY - timedelta(days=1))
    assert stock.rows(db) == []  # under two weeks of history: no forecast
    item = db.get(Item, buying.rice)
    assert item is not None
    item.reorder_level, item.reorder_quantity = D(10), D(50)
    db.flush()
    (row,) = stock.rows(db)
    assert (row.use, row.runs_out, row.high, row.quantity) == (None, None, False, D(50))
    (found,) = outlook.stock(db, checks_common.clock.now())
    assert found.reason == "10 left, at or below its reorder level."


def test_a_branch_fed_by_transfer_gets_a_transfer_not_an_order(buying: Buying) -> None:
    db, ada = buying.db, buying.actor("Ada")
    depot = items.save_warehouse(db, ada, None, code="IKJ", name="Ikeja", address="", active=True)
    _move(buying, "receipt", "500", date(2026, 9, 1))
    data = DocumentInput(
        "transfer",
        date(2026, 9, 2),
        str(buying.main),
        str(depot),
        lines=(StockInput(str(buying.rice), "100"),),
    )
    documents.post(db, ada, documents.save(db, ada, None, data))
    _move(buying, "sale", "91", date(2026, 12, 1), place=depot)
    (row,) = stock.rows(db)
    assert row.warehouse == "Ikeja" and row.from_warehouse_id == buying.main
    assert row.from_warehouse and row.quantity > 0
    with pytest.raises(ValidationFailed):  # so the same need isn't bought twice
        stock.start_requisition(db, ada, [(row.key, "5")])
    # The main store's transfer out counts as use there.
    main = next(
        p
        for p in stock.inventory.forecasts.places(db, date(2026, 9, 1))
        if p.warehouse_id == buying.main
    )
    assert main.used == 100


def test_ticked_rows_become_a_draft_requisition(buying: Buying) -> None:
    db = buying.db
    _used_up(buying)
    (row,) = stock.rows(db)
    gbenga = buying.actor("Gbenga")
    for picked, key in (
        ([], "form"),
        ([(row.key, "some")], row.key),
        ([(row.key, "9" * 40)], row.key),
        ([("x:y", "3")], "form"),
    ):
        with pytest.raises(ValidationFailed) as exc:
            stock.start_requisition(db, gbenga, picked)
        assert key in (exc.value.field_errors or {})
    with pytest.raises(PermissionDenied):
        stock.start_requisition(db, buying.actor("Dayo"), [(row.key, "60")])
    made = stock.start_requisition(db, gbenga, [(row.key, "60")])
    req = db.get(Requisition, made)
    line = db.scalars(select(RequisitionLine).where(RequisitionLine.requisition_id == made)).one()
    assert req is not None and req.status == "draft"
    assert (line.item_id, line.warehouse_id, line.quantity) == (buying.rice, buying.main, 60)
    (row,) = stock.rows(db)  # still listed, and it says it was asked for
    assert row.requested == 60 and row.on_order == 0


def test_the_figures_come_from_settings(buying: Buying) -> None:
    _used_up(buying)
    s = common.settings(buying.db)
    s.lead_days, s.spare_days, s.cover_days = 3, 1, 10
    buying.db.flush()
    assert stock.rows(buying.db) == []  # 7 days left is now enough
    s.spare_days = 5
    buying.db.flush()
    (row,) = stock.rows(buying.db)
    assert not row.high and row.quantity == 22  # 18 days of use, less 15
