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
from app.modules.finance import service as finance
from app.modules.finance.models import Account
from app.modules.inventory.models import Item, ItemCategory, Unit, Warehouse
from app.modules.pos import setup
from app.modules.pos.setup import RegisterInput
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
