"""Stage 20a (ADR 0043): what each check warns about and what it leaves alone, warnings
that close, return or stay decided, who may decide, the messages, and Explain."""

import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select, update

from app.audit.models import AuditLog
from app.core import clock
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.identity.models import User
from app.modules.assistant import providers
from app.modules.assistant import setup as assistant_setup
from app.modules.assistant.models import KINDS, AssistantRequest
from app.modules.checks import common, explain, review, service, setup, sweep
from app.modules.checks.models import Warning, WarningRecord
from app.modules.expenses import service as expenses
from app.modules.expenses.models import ExpenseDocument
from app.modules.finance import bills, payments, suppliers
from app.modules.finance.models import Bill, Journal, SupplierPayment
from app.modules.finance.suppliers import SupplierInput
from app.notifications.models import Notification
from tests.assistant.conftest import KEY, FakeProvider
from tests.checks.conftest import turn_on
from tests.expenses.conftest import JPEG, Team
from tests.finance.conftest import Finance
from tests.finance.test_payables import _direct_bill, _set_wht_rates, _supplier

pytestmark = pytest.mark.db
DAY = date(2026, 9, 1)


def _open(db: Any, check: str = "") -> list[Warning]:
    query = select(Warning).where(Warning.status == "open").order_by(Warning.found_at)
    return [w for w in db.scalars(query) if not check or w.check == check]


def _bank(f: Finance, supplier: uuid.UUID, number: str, bank: str = "Opay", who: str = "Bola"):  # type: ignore[no-untyped-def]
    row = suppliers.get(f.db, f.hr.actor(who), supplier)
    suppliers.save(
        f.db,
        f.hr.actor(who),
        supplier,
        SupplierInput(
            row.name,
            row.kind,
            row.email or "",
            "",
            "",
            row.tin or "",
            "30",
            str(row.wht_type_id),
            bank if number else "",
            ("100004" if bank == "Opay" else "058") if number else "",
            number,
            row.name if number else "",
            True,
        ),
    )


def _payment(f: Finance, supplier: uuid.UUID, bill: uuid.UUID, who: str = "Chi") -> uuid.UUID:
    _set_wht_rates(f, "5")
    data = payments.PaymentInput(
        str(supplier), DAY, str(f.account("1010").id), "", [(str(bill), "50,000")]
    )
    return payments.prepare(f.db, f.hr.actor(who), None, data)


# ------------------------------------------------------------------ bills


def test_a_likely_duplicate_bill_is_found_once_and_closes_when_deleted(finance: Finance) -> None:
    db = finance.db
    who = _supplier(finance)
    first = _direct_bill(finance, who, "INV-0012", "100,000", DAY)
    bills.approve(db, finance.hr.actor("Bola"), first)
    second = _direct_bill(finance, who, "INV 88", "100,000", DAY + timedelta(days=6))
    assert sweep.run(db) == 0  # off: nothing is looked at
    turn_on(db)
    assert sweep.run(db) == 1
    (w,) = _open(db)
    number = db.get(Bill, first).number
    assert w.reason == f"Same supplier and total as {number}, 6 days apart."
    assert w.subject == "Draft bill, Lagos Office Supplies Ltd" and w.severity == "normal"
    assert w.amount == db.get(Bill, second).total
    labels = list(db.scalars(select(WarningRecord.label).order_by(WarningRecord.position)))
    assert labels[0] == "Draft bill, ₦107,500.00, 7 Sep 2026"
    assert labels[1].startswith(f"{number}, ₦107,500.00") and labels[2].endswith(", supplier")
    assert sweep.run(db) == 0 and sweep.run(db, full=True) == 0 and len(_open(db)) == 1

    bills.delete_bill(db, finance.hr.actor("Chi"), second)
    sweep.run(db, full=True)
    db.refresh(w)
    assert w.status == "gone" and w.decided_by is None


def test_bills_too_far_apart_or_different_are_left_alone(finance: Finance) -> None:
    db = finance.db
    who, other = _supplier(finance), _supplier(finance, "Bello Foods Ltd")
    _direct_bill(finance, who, "A-1", "100,000", DAY)
    _direct_bill(finance, who, "A-2", "100,000", DAY + timedelta(days=31))
    _direct_bill(finance, who, "A-3", "90,000", DAY)
    _direct_bill(finance, other, "A-1", "100,000", DAY)
    turn_on(db)
    assert sweep.run(db, full=True) == 0
    _direct_bill(finance, who, "a3", "75,000", DAY)  # the same number, written differently
    assert sweep.run(db) == 1
    assert "invoice number" in _open(db)[0].reason and "different total" in _open(db)[0].reason


def test_only_records_made_since_checks_were_turned_on_are_checked(finance: Finance) -> None:
    db = finance.db
    who = _supplier(finance)
    old = _direct_bill(finance, who, "INV-1", "100,000", DAY)
    newer = _direct_bill(finance, who, "INV-2", "100,000", DAY)
    past = clock.now() - timedelta(days=40)
    db.execute(update(Bill).where(Bill.id.in_([old, newer])).values(created_at=past))
    turn_on(db)
    assert sweep.run(db, full=True) == 0
    _direct_bill(finance, who, "INV-3", "100,000", DAY)  # compared with the older two
    assert sweep.run(db, full=True) == 1
    assert "1 earlier bill also matches." in _open(db)[0].reason


# ------------------------------------------------------------------ bank details


def test_a_bank_change_is_sent_at_once_and_turns_high_near_a_payment(finance: Finance) -> None:
    db = finance.db
    turn_on(db)
    new = _supplier(finance, "Bello Foods Ltd")  # no bank details yet
    _bank(finance, new, "0123459023", "GTBank")
    assert sweep.run(db) == 0  # adding the first ones isn't a change
    _bank(finance, new, "")
    assert sweep.run(db) == 0
    _bank(finance, new, "0000004417")  # removing then adding others is
    assert sweep.run(db) == 1
    (w,) = _open(db, common.BANK)
    assert w.severity == "normal" and "The new account ends 4417." in w.reason
    assert dict(w.facts)["Before"] == "GTBank, account ending 9023"
    assert dict(w.facts)["Now"] == "Opay, account ending 4417"
    assert "@" not in dict(w.facts)["Changed by"]
    told = list(db.scalars(select(Notification).where(Notification.link == f"/checks/{w.id}")))
    managers = {finance.hr.org.users["Ada"], finance.hr.org.users["Bola"]}
    assert managers <= {n.user_id for n in told}
    assert finance.hr.org.users["Chi"] not in {n.user_id for n in told}
    assert all("Bello Foods Ltd" in n.title and "4417" not in f"{n.title}{n.context}" for n in told)
    assert w.told_at is not None

    bill = _direct_bill(finance, new, "B-1", "50,000", DAY)
    bills.approve(db, finance.hr.actor("Bola"), bill)
    pay = _payment(finance, new, bill)
    assert sweep.run(db) == 0  # the same warning, now High, and sent again
    db.refresh(w)
    assert w.severity == "high" and "the same day a payment was prepared" in w.reason
    again = select(Notification).where(Notification.link == f"/checks/{w.id}")
    assert len(list(db.scalars(again))) == 2 * len(told)
    # The whole account number is never kept with the warning, or sent to be explained.
    assert "0000004417" not in f"{w.facts}{w.reason}{w.brief}" and "4417" not in f"{w.brief}"

    chi = finance.hr.actor("Chi")
    shown = service.payment_notices(db, chi, pay, new, draft=True)
    assert len(shown) == 1 and shown[0].high and shown[0].link is None
    assert "Confirm it with the supplier before you pay." in shown[0].text
    assert service.notices(db, finance.hr.actor("Ada"), "supplier", new)[0].link is not None
    # A warning never blocks: someone else still approves the payment.
    payments.approve(db, finance.hr.actor("Bola"), pay)
    assert db.get(SupplierPayment, pay).status == "posted"


def test_a_payment_long_after_the_change_is_not_high(finance: Finance) -> None:
    db = finance.db
    who = _supplier(finance, bank=True)
    bill = _direct_bill(finance, who, "B-1", "50,000", DAY)
    bills.approve(db, finance.hr.actor("Bola"), bill)
    _bank(finance, who, "0000004417")
    pay = _payment(finance, who, bill)
    later = clock.now() + timedelta(days=15)
    db.execute(update(SupplierPayment).where(SupplierPayment.id == pay).values(created_at=later))
    turn_on(db)
    assert sweep.run(db, full=True) == 1 and _open(db)[0].severity == "normal"


# ------------------------------------------------------------------ journals


def test_a_manual_journal_at_an_odd_hour(finance: Finance) -> None:
    db = finance.db
    rows = [("6400", "96,000", ""), ("1010", "", "96,000")]
    ids = [finance.posted(DAY, rows, f"Journal {i}") for i in range(4)]
    today = clock.today()
    hours = (  # UTC; Lagos is an hour ahead
        datetime(today.year, today.month, today.day, 20, 59, tzinfo=UTC),  # 21:59
        datetime(today.year, today.month, today.day, 21, 0, tzinfo=UTC),  # 22:00
        datetime(today.year, today.month, today.day, 4, 59, tzinfo=UTC),  # 05:59
        datetime(today.year, today.month, today.day, 5, 0, tzinfo=UTC),  # 06:00
    )
    for journal, moment in zip(ids, hours, strict=True):
        db.execute(update(Journal).where(Journal.id == journal).values(posted_at=moment))
    turn_on(db, days_ago=2)
    assert sweep.run(db, full=True) == 2
    assert {w.reason for w in _open(db)} == {"Posted by hand at 22:00.", "Posted by hand at 05:59."}
    db.execute(update(Journal).values(source="payroll"))  # the system's own aren't checked
    sweep.run(db, full=True)
    assert _open(db) == []


# ------------------------------------------------------------------ expenses


def test_round_sums_and_the_same_amount_twice(team: Team) -> None:
    db = team.hr.db
    turn_on(db)
    small = team.claim("Efe", "19,995", "15,000", "20,001")
    expenses.submit(db, team.hr.actor("Efe"), small)
    assert sweep.run(db) == 0
    team.claim("Efe", "50,000")  # a draft isn't looked at
    assert sweep.run(db) == 0
    round_ = team.claim("Efe", "20,000", "35,000", "15,000")
    expenses.submit(db, team.hr.actor("Efe"), round_)
    assert sweep.run(db) == 2
    (sums,), (twice,) = _open(db, common.ROUND), _open(db, common.REPEAT)
    assert sums.reason == "Exactly ₦20,000.00 for Travel. 1 more round amount on the claim."
    first = db.get(ExpenseDocument, small).number
    assert twice.reason.startswith(f"{first} already has ₦15,000.00 for the same day")
    db.execute(
        update(ExpenseDocument).where(ExpenseDocument.id == round_).values(status="rejected")
    )
    sweep.run(db, full=True)
    assert _open(db) == []


def test_one_receipt_on_two_peoples_claims(team: Team, scanner: Any) -> None:
    db = team.hr.db
    turn_on(db)
    claims = []
    for who, amount in (("Efe", "1,200"), ("Femi", "3,400")):
        actor = team.hr.actor(who)
        claim = expenses.create(db, actor, kind="claim", title="Trip")
        line = expenses.save_line(
            db,
            actor,
            claim,
            None,
            day=clock.today(),
            category_id=team.category("Travel").id,
            description="Taxi",
            cost_centre_id=team.cost_centre,
            amount=amount,
            no_receipt_reason="",
        )
        expenses.attach_receipt(
            db, actor, line, filename="r.jpg", declared_mime="image/jpeg", data=JPEG
        )
        expenses.submit(db, actor, claim)
        claims.append(claim)
        later = clock.now() + timedelta(minutes=len(claims))
        db.execute(
            update(ExpenseDocument).where(ExpenseDocument.id == claim).values(submitted_at=later)
        )
    assert sweep.run(db) == 1
    (w,) = _open(db)
    first, second = (db.get(ExpenseDocument, c).number for c in claims)
    assert w.subject == second and w.reason == f"The same receipt is also on {first}."
    assert {str(team.hr.org.users[p]) for p in ("Efe", "Femi")} == set(w.involved)
    text = " ".join(w.brief)
    assert "different people" in text and "Efe" not in text and "Femi" not in text


# ------------------------------------------------------------------ deciding


def _one(finance: Finance, who: str = "Chi") -> Warning:
    """A duplicate bill drafted by Chi, or by someone else."""
    db = finance.db
    supplier = _supplier(finance)
    _direct_bill(finance, supplier, "INV-1", "100,000", DAY)
    second = _direct_bill(finance, supplier, "INV-2", "100,000", DAY)
    db.execute(update(Bill).where(Bill.id == second).values(created_by=finance.hr.org.users[who]))
    turn_on(db)
    sweep.run(db)
    return _open(db)[0]


def test_deciding_reopening_and_returning(finance: Finance) -> None:
    db, a = finance.db, finance.hr.actor
    w = _one(finance)
    with pytest.raises(PermissionDenied):
        review.listing(db, a("Chi"))
    with pytest.raises(PermissionDenied):
        review.get(db, a("Chi"), w.id)
    with pytest.raises(NotFound):
        review.get(db, a("Ada"), uuid.uuid4())
    with pytest.raises(ValidationFailed) as exc:
        review.decide(db, a("Ada"), w.id, decision="fine", note="ok")
    assert exc.value.field_errors == {"note": "Say why it's fine."}
    review.decide(db, a("Ada"), w.id, decision="fine", note="Two separate deliveries.")
    view = review.get(db, a("Ada"), w.id)
    assert w.status == "fine" and view.decided_by and view.can_reopen and not view.can_decide
    with pytest.raises(Conflict):
        review.decide(db, a("Bola"), w.id, decision="problem", note="No, it's a copy.")
    log = db.scalars(select(AuditLog).where(AuditLog.action == "checks.warning.decide")).one()
    assert log.reason == "Two separate deliveries."

    bill_id = uuid.UUID(w.key.split(":")[1])
    assert service.notices(db, a("Chi"), "bill", bill_id) == []  # fine: nothing to show
    assert sweep.run(db, full=True) == 0 and w.status == "fine"  # it doesn't come back
    db.execute(update(Bill).where(Bill.id == bill_id).values(supplier_reference="INV-1 "))
    db.expire_all()
    assert sweep.run(db) == 1 and w.status == "open" and w.note is None  # its bill changed

    review.decide(db, a("Bola"), w.id, decision="problem", note="The supplier billed twice.")
    assert "real problem" in service.notices(db, a("Chi"), "bill", bill_id)[0].text
    review.reopen(db, a("Ada"), w.id)
    assert w.status == "open" and w.decided_by is None
    found = review.listing(db, a("Ada"), q="lagos office")
    assert found.total == 1 and found.counts["open"] == 1
    assert review.listing(db, a("Ada"), q="100%").total == 0
    assert review.listing(db, a("Ada"), check=common.HOURS).total == 0


def test_nobody_decides_a_warning_about_their_own_entry(finance: Finance) -> None:
    db, a = finance.db, finance.hr.actor
    w = _one(finance, "Ada")
    assert review.get(db, a("Ada"), w.id).own and not review.get(db, a("Ada"), w.id).can_decide
    with pytest.raises(PermissionDenied):
        review.decide(db, a("Ada"), w.id, decision="fine", note="Two separate deliveries.")
    review.decide(db, a("Bola"), w.id, decision="problem", note="The supplier billed twice.")
    with pytest.raises(PermissionDenied):
        review.reopen(db, a("Ada"), w.id)


# ------------------------------------------------------------------ settings and messages


def _form(**changes: str) -> dict[str, str]:
    values = {
        "enabled": "on",
        "bill_on": "on",
        "bank_on": "on",
        "round_on": "on",
        "repeat_on": "on",
        "hours_on": "on",
        "bill_days": "30",
        "bank_days": "14",
        "round_from": "20,000",
        "round_step": "5,000",
        "hours_from": "22:00",
        "hours_to": "06:00",
        "message_at": "08:00",
    }
    return {k: v for k, v in {**values, **changes}.items() if v}


def test_settings_are_checked_and_start_from_today(finance: Finance) -> None:
    db, a = finance.db, finance.hr.actor
    row = common.settings(db)
    shown = setup.as_form(db, row)
    assert not row.enabled and "enabled" not in shown
    assert {k: v for k, v in _form().items() if k != "enabled"}.items() <= shown.items()
    with pytest.raises(PermissionDenied):
        setup.save(db, a("Chi"), _form())
    bad = _form(bill_days="0", round_step="0", hours_to="22:00", message_at="soon")
    with pytest.raises(ValidationFailed) as exc:
        setup.save(db, a("Ada"), bad)
    assert set(exc.value.field_errors or {}) == {
        "bill_days",
        "round_step",
        "hours_to",
        "message_at",
    }
    assert setup.save(db, a("Ada"), _form()) == "on"
    assert row.since is not None and common.local(row.since).strftime("%H:%M") == "00:00"
    assert common.local(row.since).date() == clock.today()
    started = row.since
    assert setup.save(db, a("Ada"), _form(bill_on="")) == "saved"
    assert row.since == started and not row.bill_on
    assert setup.save(db, a("Ada"), _form(enabled="")) == "off"


def test_a_check_switched_off_finds_nothing(finance: Finance) -> None:
    supplier = _supplier(finance)
    for reference in ("INV-1", "INV-2"):
        _direct_bill(finance, supplier, reference, "100,000", DAY)
    turn_on(finance.db)
    common.settings(finance.db).bill_on = False
    assert sweep.run(finance.db, full=True) == 0


def test_the_morning_message(finance: Finance, at: Callable[[datetime], None]) -> None:
    db = finance.db
    _one(finance)
    title = select(Notification.title).where(Notification.link == "/checks")
    day = clock.today() + timedelta(days=1)
    at(datetime(day.year, day.month, day.day, 6, 59, tzinfo=UTC))  # 07:59 in Lagos
    assert sweep.morning_message(db) == 0
    at(datetime(day.year, day.month, day.day, 7, 1, tzinfo=UTC))
    told = sweep.morning_message(db)
    assert told >= 2
    assert set(db.scalars(title)) == {"1 new warning to check"}
    assert sweep.morning_message(db) == 0  # once a day
    after = day + timedelta(days=1)
    at(datetime(after.year, after.month, after.day, 8, 0, tzinfo=UTC))
    assert sweep.morning_message(db) == 0  # nothing new: nothing sent
    assert len(list(db.scalars(title))) == told


# ------------------------------------------------------------------ explain


def test_explain_sends_only_the_facts_and_counts(finance: Finance) -> None:
    db, a = finance.db, finance.hr.actor
    w = _one(finance)
    assert explain.problem(db) is not None  # the assistant is off
    with pytest.raises(Conflict):
        explain.explain(db, a("Ada"), w.id)
    ada = db.get(User, finance.hr.org.users["Ada"])
    finance.hr.people.give(ada, "super_administrator")
    kinds = [k for k in KINDS if k != "business_records"]
    for chosen, off in ((kinds, True), (list(KINDS), False)):
        assistant_setup.save(
            db,
            a("Ada"),
            assistant_setup.SettingsInput("anthropic", "claude-opus-5-5", KEY, chosen, "200", "90"),
        )
        assistant_setup.turn_on(db, a("Ada"), accepted=True)
        assert (explain.problem(db) is not None) is off
    fake = FakeProvider()
    fake.reply = lambda *_: providers.Reply(
        {"explanation": "Two bills for one total can be a copy. Compare both invoices."}, 90, 30
    )
    providers.set_provider(fake)
    try:
        explain.explain(db, a("Ada"), w.id)
    finally:
        providers.set_provider(None)
    assert w.explanation == "Two bills for one total can be a copy. Compare both invoices."
    (call,) = fake.calls
    assert "Lagos Office Supplies Ltd" in call["prompt"] and "INV-2" in call["prompt"]
    for person in db.scalars(select(User.full_name)):
        assert person not in call["prompt"] + call["system"]
    kept = db.scalars(select(AssistantRequest)).one()
    assert kept.feature == "check" and kept.status == "ok"
    assert kept.kinds_sent == ["business_records"] and kept.inputs == {"link": f"/checks/{w.id}"}
