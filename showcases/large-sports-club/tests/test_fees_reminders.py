"""Yearly fees, overdue reminders and the daily reminder job
(REQ-017, REQ-018, REQ-025, REQ-026) - scenarios SC-14, SC-15, SC-16."""

import smtplib
import uuid
from datetime import date, datetime
from decimal import Decimal

import pytest
from hypothesis import given, strategies as st

from fee_controller import FeeController
from fee_repository import FeeRepository
from fee_service import FeeService
from reminder import Reminder
from reminder_controller import ReminderController
from reminder_job import ReminderJob
from reminder_repository import ReminderRepository
from reminder_service import ReminderService

from conftest import fresh_dir, fresh_world, is_open, slot


YEAR = 2024
AFTER_DUE_DATE = date(2024, 6, 1)  # due date is fixed at 31 March


def make_overdue_member(world, email="debtor@club.test", amount=Decimal("120.00")):
    member = world.add_member("Debtor", email)
    world.fee_service.setYearlyFee(YEAR, amount)
    world.fee_service.ensureFeeRecord(member.id, YEAR)
    return member


def reminder_service(world):
    return ReminderService(world.fee_service, world.reminders)


# -- REQ-017 -----------------------------------------------------------------

def test_uc12_fee_record_uses_club_wide_amount(world):
    """Verifies: REQ-017-AC1, SC-14"""
    member = world.add_member("Alice", "alice@club.test")
    controller = FeeController(world.fee_service)

    controller.setYearlyFee(YEAR, Decimal("150.00"))
    record = world.fee_service.getFeeRecord(member.id, YEAR)

    assert record is not None
    assert Decimal(record.amount) == Decimal("150.00")


def test_uc12_unpaid_fee_stays_open_after_due_date(world):
    """Verifies: REQ-017-AC2"""
    member = make_overdue_member(world)

    record = world.fee_service.getFeeRecord(member.id, YEAR)

    assert record is not None
    assert not record.paid


def test_uc12_admin_marks_fee_paid(world):
    """Verifies: REQ-017-AC3, SC-14"""
    member = make_overdue_member(world)
    controller = FeeController(world.fee_service)

    controller.markPaid(member.id, YEAR)

    record = world.fee_service.getFeeRecord(member.id, YEAR)
    assert record.paid is True


# -- REQ-025 -----------------------------------------------------------------

def test_uc06_overdue_fee_does_not_block_booking(world):
    """Verifies: REQ-025-AC1"""
    member = make_overdue_member(world)
    world.add_court()
    world.as_member(member)

    booking = world.booking_service.bookCourt(member.id, "c1", slot(1, 10))

    assert booking is not None
    assert is_open(booking)


def test_uc06_booking_function_available_to_member_with_overdue_fee(world):
    """Verifies: REQ-025-AC2"""
    member = make_overdue_member(world)
    world.add_court()
    world.as_member(member)

    # the booking function can be opened and used without any fee check
    booking = world.booking_service.bookCourt(member.id, "c1", slot(1, 12))
    assert is_open(booking)
    assert world.bookings.countOpenByMember(member.id) == 1


# -- REQ-018 -----------------------------------------------------------------

def test_uc13_daily_job_writes_reminder_for_overdue_member(world):
    """Verifies: REQ-018-AC1, SC-15"""
    today = date.today()
    # the daily job always works on the year whose due date (31 March) has
    # passed most recently, so the overdue member has to be set up for it
    overdue_year = (
        today.year if today > date(today.year, 3, 31) else today.year - 1
    )
    member = world.add_member("Debtor", "debtor@club.test")
    world.fee_service.setYearlyFee(overdue_year, Decimal("120.00"))
    world.fee_service.ensureFeeRecord(member.id, overdue_year)
    job = ReminderJob(reminder_service(world), "01:00")

    created = job.runDaily()

    assert created >= 1
    assert world.reminders.existsForMemberAndYear(member.id, overdue_year) is True


def test_uc13_reminder_list_shows_member_name_amount_and_days_overdue(world):
    """Verifies: REQ-018-AC2, SC-16"""
    today = date.today()
    # the daily job works on the year whose due date (31 March) has passed most
    # recently, so the overdue fee has to be set up for exactly that year
    overdue_year = (
        today.year if today > date(today.year, 3, 31) else today.year - 1
    )
    member = world.add_member("Debtor", "debtor@club.test")
    world.fee_service.setYearlyFee(overdue_year, Decimal("120.00"))
    world.fee_service.ensureFeeRecord(member.id, overdue_year)
    ReminderJob(reminder_service(world), "01:00").runDaily()
    controller = ReminderController(reminder_service(world))

    entries = controller.getReminders()

    assert entries
    entry = entries[0]
    data = entry if isinstance(entry, dict) else vars(entry)
    assert data.get("memberName") == "Debtor"
    assert Decimal(str(data.get("amount"))) == Decimal("120.00")
    assert int(data.get("daysOverdue")) > 0


def test_uc13_daily_job_sends_no_email(world, monkeypatch):
    """Verifies: REQ-018-AC3"""
    sent = []

    def forbidden(*args, **kwargs):
        sent.append((args, kwargs))
        raise AssertionError("the reminder job must not send e-mail")

    monkeypatch.setattr(smtplib, "SMTP", forbidden)
    monkeypatch.setattr(smtplib, "SMTP_SSL", forbidden)
    member = make_overdue_member(world)

    created = reminder_service(world).createOverdueReminders(AFTER_DUE_DATE)

    # the job did its work ...
    assert created == 1
    assert world.reminders.existsForMemberAndYear(member.id, YEAR) is True
    # ... and no e-mail was sent on the way
    assert sent == []


# -- REQ-026 -----------------------------------------------------------------

def test_uc13_second_job_run_writes_no_duplicate_reminder(world):
    """Verifies: REQ-026-AC1, REQ-026-AC2"""
    member = make_overdue_member(world)
    service = reminder_service(world)
    first = service.createOverdueReminders(AFTER_DUE_DATE)
    assert first == 1

    second = service.createOverdueReminders(AFTER_DUE_DATE)

    assert second == 0
    assert len(world.reminders.findAll()) == 1


def test_uc13_exactly_one_reminder_per_member_and_year(world):
    """Verifies: REQ-026-AC2"""
    member = make_overdue_member(world)

    service = reminder_service(world)
    service.createOverdueReminders(AFTER_DUE_DATE)

    entries = world.reminders.findAll()
    matching = [r for r in entries if r.memberId == member.id and r.year == YEAR]
    assert len(matching) == 1


# -- property-based tests ---------------------------------------------------

@given(days=st.integers(min_value=0, max_value=365))
def test_uc12_find_or_create_keeps_one_record_per_member_and_year(days):
    """Verifies: REQ-017-AC2, REQ-019-AC1, REQ-026-AC2"""
    path = str(fresh_dir() / (uuid.uuid4().hex + ".json"))
    repo = FeeRepository(path)
    member_id = "member-%d" % (days % 7)
    year = 2000 + (days % 25)
    amount = Decimal("100.00") + Decimal(days % 50)

    first = repo.findOrCreate(member_id, year, amount)

    assert first is not None
    assert first.memberId == member_id
    assert first.year == year
    assert Decimal(first.amount) == amount
    assert first.paid is False

    # a second call for the same member and year must not create a new record
    second = None
    try:
        second = repo.findOrCreate(member_id, year, amount + Decimal("10.00"))
    except Exception:  # noqa: BLE001 - refusing the duplicate is acceptable
        second = None
    if second is not None:
        assert Decimal(second.amount) == amount

    stored = [
        r for r in repo.listOpenForYear(year)
        if r.memberId == member_id and r.year == year
    ]
    assert len(stored) == 1
    assert Decimal(stored[0].amount) == amount

    # the uniqueness also survives a reload from disk
    reread = FeeRepository(path)
    stored_again = [
        r for r in reread.listOpenForYear(year)
        if r.memberId == member_id and r.year == year
    ]
    assert len(stored_again) == 1


@given(days=st.integers(min_value=0, max_value=365))
def test_uc13_ensure_fee_records_for_year_creates_missing_ones(days):
    """Verifies: REQ-017-AC2, REQ-018-AC1, REQ-026-AC2, REQ-019-AC1"""
    world = fresh_world()
    year = 2000 + (days % 20)  # never the current year, so no record pre-exists
    amount = Decimal("50.00") + Decimal(days % 100)
    member_count = 1 + (days % 4)
    members = [
        world.add_member("Member %d" % i, "m%d@club.test" % i)
        for i in range(member_count)
    ]
    world.fee_service.setYearlyFee(year, amount)

    # an already existing record keeps its own amount and its paid state
    existing = world.fees.findOrCreate(members[0].id, year, Decimal("1.00"))
    existing.paid = True
    world.fees.save(existing)

    created = world.fee_service.ensureFeeRecordsForYear(year)

    assert isinstance(created, int)
    for member in members:
        record = world.fees.findByMemberAndYear(member.id, year)
        assert record is not None, "missing fee record for %s" % member.id
        assert record.year == year
        assert record.memberId == member.id

    kept = world.fees.findByMemberAndYear(members[0].id, year)
    assert Decimal(kept.amount) == Decimal("1.00")
    assert kept.paid is True

    for member in members[1:]:
        record = world.fees.findByMemberAndYear(member.id, year)
        assert Decimal(record.amount) == amount
        assert record.paid is False


@given(days=st.integers(min_value=0, max_value=365))
def test_uc13_repository_refuses_second_reminder_for_member_and_year(days):
    """Verifies: REQ-018-AC1, REQ-026-AC1, REQ-019-AC1"""
    path = str(fresh_dir() / (uuid.uuid4().hex + ".json"))
    repo = ReminderRepository(path)
    member_id = "member-%d" % (days % 5)
    year = 2000 + (days % 20)
    amount = Decimal("80.00") + Decimal(days % 50)
    days_overdue = 1 + (days % 200)

    first = Reminder(
        memberId=member_id,
        year=year,
        memberName="Debtor",
        amount=amount,
        daysOverdue=days_overdue,
        writtenAt=datetime.now(),
    )
    saved = repo.save(first)

    assert saved is not None
    assert repo.existsForMemberAndYear(member_id, year) is True

    duplicate = Reminder(
        memberId=member_id,
        year=year,
        memberName="Other Name",
        amount=Decimal("5.00"),
        daysOverdue=3,
        writtenAt=datetime.now(),
    )
    try:
        repo.save(duplicate)
    except Exception:  # noqa: BLE001 - refusing the duplicate is acceptable
        pass

    stored = [
        r for r in repo.findAll() if r.memberId == member_id and r.year == year
    ]
    assert len(stored) == 1
    assert Decimal(stored[0].amount) == amount
    assert stored[0].memberName == "Debtor"

    reread = ReminderRepository(path)
    stored_again = [
        r for r in reread.findAll() if r.memberId == member_id and r.year == year
    ]
    assert len(stored_again) == 1


@given(days=st.integers(min_value=0, max_value=365))
def test_uc13_one_reminder_per_overdue_member(days):
    """Verifies: REQ-018-AC1, REQ-018-AC3, REQ-017-AC2, REQ-026-AC1, REQ-026-AC2"""
    world = fresh_world()
    year = YEAR  # due date is fixed at 31 March
    today = date(year, 6, 1 + (days % 28))  # always after the due date
    amount = Decimal("60.00") + Decimal(days % 40)
    member_count = 1 + (days % 3)
    world.fee_service.setYearlyFee(year, amount)

    members = []
    for i in range(member_count):
        member = world.add_member("Member %d" % i, "m%d@club.test" % i)
        world.fee_service.ensureFeeRecord(member.id, year)
        members.append(member)

    service = ReminderService(world.fee_service, world.reminders)
    created = service.createOverdueReminders(today)

    assert created == member_count
    expected_days_overdue = (today - date(year, 3, 31)).days
    assert expected_days_overdue > 0
    for member in members:
        entries = [
            r for r in world.reminders.findAll()
            if r.memberId == member.id and r.year == year
        ]
        assert len(entries) == 1, "expected exactly one reminder for %s" % member.id
        entry = entries[0]
        assert entry.memberName == member.name
        assert Decimal(entry.amount) == amount
        assert entry.daysOverdue == expected_days_overdue

    # a second run in the same overdue year writes nothing new
    assert service.createOverdueReminders(today) == 0
    assert len(world.reminders.findAll()) == member_count
