"""POS fixtures. Chi is a POS Manager; Dayo and Efe are POS Supervisors; Hauwa just
works here. Two branches (Lekki, a restaurant-to-be, and Wuse), the seeded MAIN store,
and two stock items: Coca-Cola 50cl and Peak milk."""

import uuid
from dataclasses import dataclass, field
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core import clock
from app.identity.models import User
from app.modules.finance import periods
from app.modules.finance import service as finance
from app.modules.finance.models import Account
from app.modules.hr.models import Employee
from app.modules.inventory.models import Item, ItemCategory, Unit, Warehouse
from app.modules.pos import catalogue, setup
from app.modules.pos.catalogue import ProductInput
from app.modules.pos.models import Tender
from app.modules.pos.setup import BranchInput, RegisterInput
from app.org.models import Branch
from tests.authz.conftest import People, people  # noqa: F401  (re-exported fixtures)
from tests.hr.conftest import Hr, hr  # noqa: F401
from tests.org.conftest import Org, org  # noqa: F401


@dataclass
class Shop:
    hr: Hr
    branches: dict[str, uuid.UUID] = field(default_factory=dict)
    items: dict[str, uuid.UUID] = field(default_factory=dict)
    main: uuid.UUID | None = None

    @property
    def db(self):  # type: ignore[no-untyped-def]
        return self.hr.db

    def actor(self, who: str):  # type: ignore[no-untyped-def]
        return self.hr.actor(who)

    def account(self, code: str) -> Account:
        return self.db.scalars(select(Account).where(Account.code == code)).one()

    def till(self, code: str = "LAG-01", branch: str = "Lekki") -> uuid.UUID:
        return setup.save_register(
            self.db,
            self.actor("Chi"),
            None,
            RegisterInput(
                code, "Front counter", str(self.branches[branch]), str(self.main), "", "80", True
            ),
        )

    def receive(self, item: str, quantity: str, value: str) -> None:
        """Put stock in the MAIN store, as a goods receipt would."""
        assert self.main is not None
        finance.link().move_in(
            self.db,
            finance.StockSource(
                "receipt", "goods_receipt", uuid.uuid4(), "GRN-T", clock.today(), None
            ),
            finance.StockLine("line_0", self.items[item], self.main, Decimal(quantity)),
            Decimal(value),
        )


@pytest.fixture()
def shop(hr: Hr) -> Shop:  # noqa: F811
    db = hr.db
    for who, template in (
        ("Chi", "pos_manager"),
        ("Dayo", "pos_supervisor"),
        ("Efe", "pos_supervisor"),
    ):
        user = db.get(User, hr.org.users[who])
        assert user is not None
        hr.people.give(user, template)
    s = Shop(hr)
    for code, name in (("LKK", "Lagos Lekki"), ("WSE", "Abuja Wuse")):
        b = Branch(code=code, name=name)
        db.add(b)
        db.flush()
        s.branches[name.split()[1]] = b.id
    s.main = db.scalars(select(Warehouse.id).where(Warehouse.code == "MAIN")).one()
    category = db.scalars(select(ItemCategory.id)).first()
    unit = db.scalars(select(Unit.id).where(Unit.code == "EA")).one()
    for code, name in (("ITM-COKE", "Coca-Cola 50cl"), ("ITM-PEAK", "Peak milk tin 400g")):
        item = Item(code=code, name=name, category_id=category, unit_id=unit)
        db.add(item)
        db.flush()
        s.items[name.split()[0]] = item.id
    return s


@dataclass
class Counter:
    """A Lekki till ready to sell: the 2026 year open, Femi a cashier at Lekki, Dayo a
    supervisor at Lekki, Efe a supervisor at Wuse, Bola a Finance Manager; Coca-Cola (stock,
    24 at ₦400 each) and Delivery packaging (a service), both VAT standard-rated."""

    shop: Shop
    till: uuid.UUID
    coke: uuid.UUID
    packaging: uuid.UUID
    peak: uuid.UUID

    @property
    def db(self):  # type: ignore[no-untyped-def]
        return self.shop.db

    def actor(self, who: str):  # type: ignore[no-untyped-def]
        return self.shop.actor(who)

    def tender(self, kind: str) -> uuid.UUID:
        return self.db.scalars(select(Tender.id).where(Tender.kind == kind)).first()


def _place(db, staff: Hr, who: str, branch: uuid.UUID) -> None:  # type: ignore[no-untyped-def]
    employee = db.get(Employee, staff.org.employees[who])
    employee.branch_id = branch
    db.flush()


@pytest.fixture()
def counter(shop: Shop) -> Counter:
    db, people_ = shop.db, shop.hr
    for who, template in (("Femi", "cashier"), ("Bola", "finance_manager")):
        user = db.get(User, people_.org.users[who])
        assert user is not None
        people_.people.give(user, template)
    _place(db, people_, "Femi", shop.branches["Lekki"])
    _place(db, people_, "Dayo", shop.branches["Lekki"])
    _place(db, people_, "Efe", shop.branches["Wuse"])
    periods.open_year(db, people_.actor("Bola"), clock.today().year)
    setup.save_branch(
        db,
        shop.actor("Chi"),
        shop.branches["Lekki"],
        BranchInput(
            False,
            str(shop.account("1030").id),
            [(True, "08:00", "22:00")] * 7,
            False,
            "10",
            ["dine_in"],
            False,
            "5",
            ["dine_in"],
        ),
    )
    till = shop.till()
    shop.receive("Coca-Cola", "24", "9600.00")
    shop.receive("Peak", "2", "5000.00")
    income = str(shop.account("4100").id)

    def product(name: str, kind: str, item: str, price: str, vat: str = "standard") -> uuid.UUID:
        return catalogue.save_product(
            db,
            shop.actor("Chi"),
            None,
            ProductInput(
                kind,
                str(shop.items[item]) if item else "",
                name,
                "",
                "",
                price,
                vat,
                income,
                [],
                [],
                True,
            ),
        )

    return Counter(
        shop,
        till,
        product("Coca-Cola 50cl", "stock", "Coca-Cola", "500.00"),
        product("Delivery packaging", "service", "", "200.00"),
        product("Peak milk tin", "stock", "Peak", "3200.00", "exempt"),
    )
