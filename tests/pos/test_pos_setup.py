"""Phase 15a (ADR 0037): the seeded accounts and tenders; tills; tenders and discount
presets; a branch's POS settings, opening hours, charges and closed dates; products with
barcodes, branch prices and availability; VAT worked out of inclusive prices; and
supervisors' PINs with their lock."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.audit.models import AuditLog
from app.core import clock
from app.core.errors import PermissionDenied, ValidationFailed
from app.modules.finance.models import BankAccount
from app.modules.pos import catalogue, common, pins, setup
from app.modules.pos.catalogue import BranchPriceInput, Filters, ProductInput
from app.modules.pos.models import Barcode, BranchPrice, OpeningHours, SupervisorPin
from app.modules.pos.setup import (
    BranchInput,
    DiscountInput,
    RegisterInput,
    SettingsInput,
    TenderInput,
)
from tests.pos.conftest import Shop

pytestmark = pytest.mark.db

D = Decimal
WEEK = [(True, "10:00", "22:00")] * 6 + [(True, "12:00", "21:00")]


def _errors(exc: pytest.ExceptionInfo[ValidationFailed]) -> dict[str, str]:
    return exc.value.field_errors or {}


def _product(
    s: Shop,
    name: str = "Coca-Cola 50cl",
    *,
    kind: str = "stock",
    item: str = "Coca-Cola",
    price: str = "500.00",
    barcodes: tuple[str, ...] = (),
    branches: tuple[BranchPriceInput, ...] = (),
    code: str = "",
    vat: str = "standard",
):  # type: ignore[no-untyped-def]
    return catalogue.save_product(
        s.db,
        s.actor("Chi"),
        None,
        ProductInput(
            kind=kind,
            item_id=str(s.items[item]) if kind == "stock" else "",
            name=name,
            code=code,
            section_id="",
            price=price,
            vat_code=vat,
            income_account_id=str(s.account("4100").id),
            barcodes=list(barcodes),
            branches=list(branches),
            is_active=True,
        ),
    )


def test_the_migration_seeds_accounts_tenders_and_settings(shop: Shop) -> None:
    for code in ("1030", "1330", "1340", "1350", "2230", "4300", "4310", "6920"):
        assert shop.account(code).is_active
    assert shop.account("1030").cash_flow == "cash"
    cash = shop.account("1030")
    assert shop.db.scalars(select(BankAccount).where(BankAccount.account_id == cash.id)).one()
    rows = setup.tenders(shop.db)
    assert [(r.tender.name, r.tender.kind) for r in rows] == [
        ("Cash", "cash"),
        ("Card", "card"),
        ("Bank transfer", "transfer"),
        ("Online payment", "online"),  # 15f: paid through the bot
    ]
    assert rows[3].account == "1350 Online payments clearing" and not rows[3].tender.allowed_offline
    assert rows[0].account is None and rows[1].account == "1330 Card settlements receivable"
    settings = common.settings(shop.db)
    assert (settings.pin_max_tries, settings.pin_lock_minutes) == (5, 15)
    assert settings.over_short_account_id == shop.account("6920").id


def test_tills(shop: Shop) -> None:
    till = shop.till()
    rows = setup.registers(shop.db)
    assert [(r.register.code, r.branch, r.warehouse) for r in rows] == [
        ("LAG-01", "Lagos Lekki", "Main store")
    ]
    with pytest.raises(ValidationFailed) as exc:
        shop.till()  # the same code again
    assert "already a till" in _errors(exc)["code"]
    with pytest.raises(ValidationFailed) as exc:
        setup.save_register(
            shop.db,
            shop.actor("Chi"),
            None,
            RegisterInput("lag 02!", "", "", "", "", "70", True),
        )
    assert set(_errors(exc)) == {"code", "name", "branch_id", "warehouse_id", "receipt_width"}
    setup.save_register(
        shop.db,
        shop.actor("Chi"),
        till,
        RegisterInput(
            "lag-01", "Bar till", str(shop.branches["Lekki"]), str(shop.main), "", "58", False
        ),
    )
    row = setup.registers(shop.db)[0].register
    assert (row.code, row.name, row.receipt_width, row.is_active) == (
        "LAG-01",
        "Bar till",
        58,
        False,
    )
    with pytest.raises(PermissionDenied):
        setup.save_register(
            shop.db, shop.actor("Dayo"), None, RegisterInput("X-1", "X", "", "", "", "80", True)
        )
    audited = shop.db.scalars(select(AuditLog.action).where(AuditLog.entity_id == str(till))).all()
    assert audited.count("pos.register.save") == 2


def test_tenders_and_discount_presets(shop: Shop) -> None:
    chi = shop.actor("Chi")
    with pytest.raises(ValidationFailed) as exc:
        setup.save_tender(shop.db, chi, None, TenderInput("Moniepoint", "card", "", True, True))
    assert "account_id" in _errors(exc)
    with pytest.raises(ValidationFailed) as exc:  # income isn't where a payment lands
        setup.save_tender(
            shop.db,
            chi,
            None,
            TenderInput("Moniepoint", "card", str(shop.account("4100").id), True, True),
        )
    assert "account_id" in _errors(exc)
    tender = setup.save_tender(
        shop.db,
        chi,
        None,
        TenderInput("Moniepoint", "card", str(shop.account("1330").id), False, True),
    )
    with pytest.raises(ValidationFailed) as exc:
        setup.save_tender(shop.db, chi, None, TenderInput("moniepoint", "cash", "", True, True))
    assert "already a tender" in _errors(exc)["name"]
    names = [r.tender.name for r in setup.tenders(shop.db)]
    assert names[-1] == "Moniepoint" and tender

    with pytest.raises(ValidationFailed) as exc:
        setup.save_discount(
            shop.db, chi, None, DiscountInput("Staff", "percent", "120", "sale", True)
        )
    assert "value" in _errors(exc)
    setup.save_discount(
        shop.db, chi, None, DiscountInput("Staff 10%", "percent", "10", "sale", True)
    )
    setup.save_discount(
        shop.db, chi, None, DiscountInput("₦500 off", "amount", "500", "line", True)
    )
    # Sorted by name, but where "₦" falls depends on the database's collation.
    assert sorted((d.name, d.value) for d in setup.discounts(shop.db)) == sorted(
        [("Staff 10%", D("10.00")), ("₦500 off", D("500.00"))]
    )
    with pytest.raises(PermissionDenied):  # discounts are the catalogue's
        setup.save_discount(
            shop.db, shop.actor("Dayo"), None, DiscountInput("X", "percent", "5", "sale", True)
        )


def test_accounts_and_pin_lock_settings(shop: Shop) -> None:
    chi = shop.actor("Chi")
    good = SettingsInput(
        str(shop.account("4300").id),
        str(shop.account("2230").id),
        str(shop.account("4310").id),
        str(shop.account("6920").id),
        "Goods sold can be returned within 7 days with this receipt.",
        "6",
        "30",
    )
    setup.save_settings(shop.db, chi, good)
    row = common.settings(shop.db)
    assert (row.pin_max_tries, row.pin_lock_minutes) == (6, 30)
    assert row.receipt_footer and row.receipt_footer.startswith("Goods sold")
    with pytest.raises(ValidationFailed) as exc:
        setup.save_settings(
            shop.db,
            chi,
            SettingsInput(
                str(shop.account("1030").id),  # an asset, not income
                str(shop.account("2230").id),
                str(shop.account("4310").id),
                str(shop.account("4300").id),  # income, not an expense
                "",
                "2",
                "0",
            ),
        )
    assert set(_errors(exc)) == {
        "service_charge_account_id",
        "over_short_account_id",
        "pin_max_tries",
        "pin_lock_minutes",
    }


def _branch(shop: Shop, **changes):  # type: ignore[no-untyped-def]
    data = {
        "is_restaurant": True,
        "cash_account_id": str(shop.account("1030").id),
        "hours": WEEK,
        "service_charge_on": True,
        "service_charge_pct": "10",
        "service_charge_types": ["dine_in"],
        "consumption_tax_on": False,
        "consumption_tax_pct": "5",
        "consumption_tax_types": ["dine_in", "takeaway", "delivery"],
    }
    data.update(changes)
    setup.save_branch(shop.db, shop.actor("Chi"), shop.branches["Lekki"], BranchInput(**data))


def test_a_branch_hours_charges_and_closed_dates(shop: Shop) -> None:
    lekki = shop.branches["Lekki"]
    view = setup.branch_view(shop.db, lekki)
    assert not view.is_set_up and view.cash_account == "1030 Cash at tills"
    assert (view.service_charge_pct, view.consumption_tax_pct) == (D(10), D(5))
    _branch(shop)
    view = setup.branch_view(shop.db, lekki)
    assert view.is_set_up and view.is_restaurant and view.service_charge_on
    assert view.hours[6].opens.hour == 12 and view.hours_summary == "Open 7 days a week"

    closed_sunday = [*WEEK[:6], (False, "", "")]
    _branch(shop, hours=closed_sunday, consumption_tax_on=True, consumption_tax_types=["takeaway"])
    view = setup.branch_view(shop.db, lekki)
    assert not view.hours[6].is_open and view.consumption_tax_types == ["takeaway"]
    assert (
        shop.db.scalar(
            select(OpeningHours.id).where(
                OpeningHours.branch_id == lekki, OpeningHours.weekday == 6
            )
        )
        is None
    )

    with pytest.raises(ValidationFailed) as exc:
        _branch(
            shop,
            hours=[(True, "10:00", "10:00"), (True, "late", "22:00"), *WEEK[2:]],
            service_charge_pct="120",
            service_charge_types=[],
            cash_account_id=str(shop.account("4100").id),
        )
    assert set(_errors(exc)) == {
        "closes_0",
        "opens_1",
        "service_charge_pct",
        "service_charge_types",
        "cash_account_id",
    }

    christmas = date(clock.today().year, 12, 25)
    setup.add_closed_date(shop.db, shop.actor("Chi"), lekki, day=christmas, reason="Christmas Day")
    with pytest.raises(ValidationFailed) as exc:
        setup.add_closed_date(shop.db, shop.actor("Chi"), lekki, day=christmas, reason="Again")
    assert "already closed" in _errors(exc)["closed_day"]
    view = setup.branch_view(shop.db, lekki)
    assert [(c.day, c.reason) for c in view.closed] == [(christmas, "Christmas Day")]
    setup.remove_closed_date(shop.db, shop.actor("Chi"), lekki, view.closed[0].id)
    assert setup.branch_view(shop.db, lekki).closed == []
    with pytest.raises(PermissionDenied):
        setup.save_branch(
            shop.db,
            shop.actor("Hauwa"),
            lekki,
            BranchInput(False, "", WEEK, False, "0", [], False, "0", []),
        )


def test_products_barcodes_and_branch_prices(shop: Shop) -> None:
    chi = shop.actor("Chi")
    lekki, wuse = shop.branches["Lekki"], shop.branches["Wuse"]
    coke = _product(
        shop,
        barcodes=("5449000000996", " 5449000000996 ", ""),
        branches=(
            BranchPriceInput(str(lekki), "550.00", True),
            BranchPriceInput(str(wuse), "", True),  # the default: nothing stored
        ),
    )
    view = catalogue.get_product(shop.db, chi, coke)
    assert view.product.code == "PRD-00001" and view.product.name == "Coca-Cola 50cl"
    assert view.barcodes == ["5449000000996"]
    assert {(b.branch, b.price, b.is_available) for b in view.branches} == {
        ("Lagos Lekki", D("550.00"), True),
        ("Abuja Wuse", None, True),
    }
    assert shop.db.scalar(select(BranchPrice.id).where(BranchPrice.branch_id == wuse)) is None

    with pytest.raises(ValidationFailed) as exc:  # a barcode belongs to one product
        _product(shop, "Peak milk", item="Peak", barcodes=("5449000000996",))
    assert "already on Coca-Cola 50cl" in _errors(exc)["barcodes"]
    with pytest.raises(ValidationFailed) as exc:
        _product(shop, "", kind="stock", item="Coca-Cola", price="-1", code="PRD-00001")
    assert {"price", "code"} <= set(_errors(exc))
    with pytest.raises(ValidationFailed) as exc:
        _product(shop, "Party jollof", kind="recipe", price="6800")
    assert "recipe" in _errors(exc)  # a recipe needs its ingredients (15d)

    packaging = _product(shop, "Delivery packaging", kind="service", price="200", code="srv-01")
    assert catalogue.get_product(shop.db, chi, packaging).product.code == "SRV-01"

    # Back to the defaults at Lekki, unavailable at Wuse; the barcode comes off.
    catalogue.save_product(
        shop.db,
        chi,
        coke,
        ProductInput(
            "stock",
            str(shop.items["Coca-Cola"]),
            "Coca-Cola 50cl",
            "",
            "",
            "500",
            "standard",
            str(shop.account("4100").id),
            [],
            [BranchPriceInput(str(lekki), "", True), BranchPriceInput(str(wuse), "", False)],
            True,
        ),
    )
    assert shop.db.scalars(select(Barcode).where(Barcode.product_id == coke)).all() == []
    own = shop.db.scalars(select(BranchPrice).where(BranchPrice.product_id == coke)).all()
    assert [(p.branch_id, p.price, p.is_available) for p in own] == [(wuse, None, False)]
    with pytest.raises(PermissionDenied):
        catalogue.get_product(shop.db, shop.actor("Dayo"), coke)


def test_availability_and_the_product_list(shop: Shop) -> None:
    chi, lekki = shop.actor("Chi"), shop.branches["Lekki"]
    shop.till()  # Lekki's till sells from MAIN
    coke = _product(shop, barcodes=("5449000000996",))
    _product(shop, "Delivery packaging", kind="service", price="200")

    def rows(**f):  # type: ignore[no-untyped-def]
        return {
            r.product.name: r.availability
            for r in catalogue.products(
                shop.db, chi, Filters(branch_id=lekki, **f), today=clock.today()
            )
        }

    assert rows() == {"Coca-Cola 50cl": "out_of_stock", "Delivery packaging": "available"}
    shop.receive("Coca-Cola", "24", "9600")
    assert rows()["Coca-Cola 50cl"] == "available"
    assert rows(q="544900") == {"Coca-Cola 50cl": "available"}  # by barcode
    assert rows(kind="service") == {"Delivery packaging": "available"}
    shop.db.add(BranchPrice(product_id=coke, branch_id=lekki, is_available=False))
    shop.db.flush()
    assert rows(availability="unavailable") == {"Coca-Cola 50cl": "unavailable"}
    # Wuse has no till, so nothing is on hand there.
    wuse = catalogue.products(
        shop.db, chi, Filters(branch_id=shop.branches["Wuse"]), today=clock.today()
    )
    assert {r.product.name: r.availability for r in wuse}["Coca-Cola 50cl"] == "out_of_stock"


def test_vat_comes_out_of_inclusive_prices(shop: Shop) -> None:
    today = clock.today()
    assert catalogue.vat_preview(shop.db, D("500.00"), "standard", today) == (
        D("34.88"),
        D("465.12"),
    )
    assert catalogue.vat_preview(shop.db, D("3200.00"), "exempt", today) == (D(0), D("3200.00"))
    assert common.vat_in(D("4500.00"), D("7.5")) == D("313.95")
    assert catalogue.vat_label(shop.db, "standard", today) == "Standard 7.5%"


def test_pin_rules() -> None:
    assert pins.problems("12") == "Use 4 to 6 digits."
    assert pins.problems("12a4") == "Use 4 to 6 digits."
    assert pins.problems("1111") == "Don't repeat one digit."
    assert pins.problems("1234") and pins.problems("654321")
    assert pins.problems("2580") is None and pins.problems("739104") is None


def test_supervisor_pins_and_the_lock(shop: Shop) -> None:
    dayo, efe, hauwa = shop.actor("Dayo"), shop.actor("Efe"), shop.actor("Hauwa")
    dayo_id = dayo.user_id
    assert not pins.status(shop.db, dayo).is_set
    with pytest.raises(ValidationFailed) as exc:
        pins.set_pin(shop.db, dayo, pin="2580", again="2581")
    assert _errors(exc) == {"pin_again": "The two PINs don't match."}
    pins.set_pin(shop.db, dayo, pin="2580", again="2580")
    row = shop.db.get(SupervisorPin, dayo_id)
    assert row is not None and row.pin_hash.startswith("$argon2") and "2580" not in row.pin_hash
    with pytest.raises(PermissionDenied):
        pins.set_pin(shop.db, hauwa, pin="2580", again="2580")

    # Approving: never your own request, only a supervisor, only with a PIN.
    assert pins.verify(shop.db, dayo_id, "2580", asked_by=dayo) == (
        "Another supervisor approves this, not you."
    )
    assert pins.verify(shop.db, hauwa.user_id, "2580", asked_by=efe) == (
        "That person can't approve at the till."
    )
    assert pins.verify(shop.db, efe.user_id, "2580", asked_by=hauwa) == (
        "That supervisor hasn't set a PIN yet."
    )
    assert pins.verify(shop.db, dayo_id, "2580", asked_by=hauwa) is None
    assert pins.status(shop.db, dayo).last_used_at is not None

    for _ in range(4):
        assert pins.verify(shop.db, dayo_id, "0000", asked_by=hauwa) == "Wrong PIN."
    assert pins.verify(shop.db, dayo_id, "0000", asked_by=hauwa) == (
        "Wrong PIN. It's locked for a while now."
    )
    assert pins.status(shop.db, dayo).is_locked
    assert "locked" in (pins.verify(shop.db, dayo_id, "2580", asked_by=hauwa) or "")
    actions = shop.db.scalars(
        select(AuditLog.action).where(AuditLog.entity_id == str(dayo_id))
    ).all()
    assert actions.count("pos.pin.wrong") == 4 and actions.count("pos.pin.locked") == 1

    row.locked_until = clock.now() - timedelta(minutes=1)  # the lock runs out
    shop.db.flush()
    assert pins.verify(shop.db, dayo_id, "2580", asked_by=hauwa) is None
    pins.set_pin(shop.db, dayo, pin="739104", again="739104")  # changing it also unlocks
    assert pins.verify(shop.db, dayo_id, "739104", asked_by=hauwa) is None
