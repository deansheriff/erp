"""Chat bot fixtures (ADR 0038). On top of the POS shop: Chi is a POS Manager and also a
Bot Manager; Hauwa just works here. Lekki is a restaurant, Wuse isn't. The seeded 1010
bank account has its details filled in, so customers can be told to pay into it."""

import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy import select

from app.identity.models import User
from app.modules.assistant.models import AssistantSettings
from app.modules.finance.models import Account, BankAccount
from app.modules.pos import setup as pos_setup
from app.modules.pos.setup import BranchInput
from tests.authz.conftest import people  # noqa: F401  (re-exported fixtures)
from tests.hr.conftest import hr  # noqa: F401
from tests.org.conftest import org  # noqa: F401
from tests.pos.conftest import Shop, shop  # noqa: F401


@dataclass
class Bot:
    shop: Shop
    lekki: uuid.UUID
    wuse: uuid.UUID
    bank: uuid.UUID

    @property
    def db(self):  # type: ignore[no-untyped-def]
        return self.shop.db

    def actor(self, who: str):  # type: ignore[no-untyped-def]
        return self.shop.actor(who)

    def accept_customer_chats(self) -> None:
        """As a Super Administrator would in Assistant settings."""
        row = self.db.get(AssistantSettings, 1)
        assert row is not None
        row.enabled = True
        row.kinds = row.accepted_kinds = ["customer_chats"]
        row.accepted_provider = row.provider
        self.db.flush()


@pytest.fixture()
def bot(shop: Shop) -> Bot:  # noqa: F811
    db = shop.db
    chi = db.get(User, shop.hr.org.users["Chi"])
    assert chi is not None
    shop.hr.people.give(chi, "bot_manager")
    pos_setup.save_branch(
        db,
        shop.actor("Chi"),
        shop.branches["Lekki"],
        BranchInput(
            True,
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
    bank = db.scalars(
        select(BankAccount)
        .join(Account, Account.id == BankAccount.account_id)
        .where(Account.code == "1010")
    ).one()
    bank.bank_name, bank.account_number, bank.account_name = "GTBank", "0123456789", "Mama Put"
    db.flush()
    return Bot(shop, shop.branches["Lekki"], shop.branches["Wuse"], bank.id)
