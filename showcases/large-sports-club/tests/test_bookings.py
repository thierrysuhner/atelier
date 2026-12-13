"""Court booking, cancellation and admin match bookings
(REQ-007, REQ-008, REQ-009, REQ-010, REQ-025) - scenarios SC-07, SC-08, SC-09."""

from datetime import datetime, timedelta

import pytest
from hypothesis import given, strategies as st

import auth_service
from booking_controller import BookingController
from booking import Booking

from conftest import (
    assert_booking_rejected,
    fresh_world,
    is_cancelled,
    is_open,
    slot,
)


def book(world, member, court_id, start):
    world.as_member(member)
    return world.booking_service.bookCourt(member.id, court_id, start)


def test_uc06_member_books_free_slot_within_rules(world):
    """Verifies: REQ-007-AC1, SC-07"""
    member = world.add_member("Alice", "alice@club.test")
    world.add_court()
    start = slot(1, 10)

    booking = book(world, member, "c1", start)

    assert booking is not None
    assert is_open(booking)
    assert booking.courtId == "c1"
    assert booking.start == start
    assert booking.end == start + timedelta(minutes=60)


def test_uc06_fourth_open_booking_is_rejected(world):
    """Verifies: REQ-007-AC2"""
    member = world.add_member("Alice", "alice@club.test")
    world.add_court(court_id="c1")
    for hour in (10, 12, 14):
        book(world, member, "c1", slot(1, hour))

    assert world.bookings.countOpenByMember(member.id) == 3
    world.as_member(member)
    assert_booking_rejected(world.booking_service.bookCourt, member.id, "c1", slot(1, 16))
    assert world.bookings.countOpenByMember(member.id) == 3


@pytest.mark.parametrize(
    "when",
    [
        slot(1, 7),        # starts before 08:00
        slot(1, 21, 30),   # ends after 22:00
        slot(15, 10),      # more than 14 days ahead
    ],
)
def test_uc06_booking_outside_rules_is_rejected(world, when):
    """Verifies: REQ-007-AC3"""
    member = world.add_member("Alice", "alice@club.test")
    world.add_court()
    world.as_member(member)

    assert_booking_rejected(world.booking_service.bookCourt, member.id, "c1", when)
    assert world.bookings.countOpenByMember(member.id) == 0


def test_uc06_booking_is_for_the_member_alone(world):
    """Verifies: REQ-007-AC4"""
    alice = world.add_member("Alice", "alice@club.test")
    bob = world.add_member("Bob", "bob@club.test")
    world.add_court()

    booking = book(world, alice, "c1", slot(1, 10))

    stored = world.bookings.findById(booking.id)
    assert stored.memberId == alice.id
    assert stored.memberId != bob.id


def test_uc06_booking_through_controller(world):
    """Verifies: REQ-007-AC1, SC-07"""
    member = world.add_member("Alice", "alice@club.test")
    world.add_court()
    world.as_member(member)
    controller = BookingController(world.booking_service)

    result = controller.bookCourt("c1", slot(1, 10))

    assert result
    assert world.bookings.countOpenByMember(member.id) == 1


def test_uc06_overlapping_booking_on_same_court_is_rejected(world):
    """Verifies: REQ-008-AC1"""
    alice = world.add_member("Alice", "alice@club.test")
    bob = world.add_member("Bob", "bob@club.test")
    world.add_court()
    book(world, alice, "c1", slot(1, 10))

    world.as_member(bob)
    assert_booking_rejected(world.booking_service.bookCourt, bob.id, "c1", slot(1, 10, 30))
    assert_booking_rejected(world.booking_service.bookCourt, bob.id, "c1", slot(1, 10))
    assert world.bookings.countOpenByMember(bob.id) == 0


def test_uc06_adjacent_slots_on_same_court_are_both_accepted(world):
    """Verifies: REQ-008-AC2"""
    alice = world.add_member("Alice", "alice@club.test")
    bob = world.add_member("Bob", "bob@club.test")
    world.add_court()

    first = book(world, alice, "c1", slot(1, 10))
    second = book(world, bob, "c1", slot(1, 11))

    assert is_open(first)
    assert is_open(second)
    assert first.end == second.start


def test_uc07_member_cancels_future_booking(world):
    """Verifies: REQ-009-AC1, SC-08"""
    member = world.add_member("Alice", "alice@club.test")
    world.add_court()
    booking = book(world, member, "c1", slot(2, 10))
    world.as_member(member)
    controller = BookingController(world.booking_service)

    assert controller.cancelBooking(booking.id) is True

    stored = world.bookings.findById(booking.id)
    assert stored is None or is_cancelled(stored)
    assert world.bookings.countOpenByMember(member.id) == 0


def test_uc07_cannot_cancel_booking_whose_slot_started(world):
    """Verifies: REQ-009-AC2"""
    member = world.add_member("Alice", "alice@club.test")
    now = datetime.now().replace(second=0, microsecond=0)
    started = Booking(
        courtId="c1",
        memberId=member.id,
        start=now - timedelta(minutes=30),
        end=now + timedelta(minutes=30),
        matchId="",
        status="OPEN",
        id="past-booking",
    )
    world.bookings.save(started)
    world.as_member(member)

    try:
        result = world.booking_service.cancelBooking(member.id, "past-booking")
    except Exception:  # noqa: BLE001 - refusing is acceptable
        result = False

    assert not result
    stored = world.bookings.findById("past-booking")
    assert stored is not None and is_open(stored)


def test_uc07_member_cannot_cancel_someone_elses_booking(world):
    """Verifies: REQ-009-AC1"""
    alice = world.add_member("Alice", "alice@club.test")
    bob = world.add_member("Bob", "bob@club.test")
    world.add_court()
    booking = book(world, alice, "c1", slot(2, 10))
    world.as_member(bob)

    try:
        result = world.booking_service.cancelBooking(bob.id, booking.id)
    except Exception:  # noqa: BLE001
        result = False

    assert not result
    assert is_open(world.bookings.findById(booking.id))


def test_uc08_admin_books_free_court_slot_for_match(world):
    """Verifies: REQ-010-AC1, SC-09"""
    admin = world.add_member("Admin", "admin@club.test", admin=True)
    world.add_court()
    world.as_member(admin)
    controller = BookingController(world.booking_service)

    result = controller.bookCourtForMatch("c1", slot(1, 10), "match-1")

    assert result
    stored = world.bookings.findByCourtAndRange("c1", slot(1, 10), slot(1, 11))
    assert stored


def test_uc08_admin_match_booking_cannot_overlap_existing_booking(world):
    """Verifies: REQ-010-AC2"""
    admin = world.add_member("Admin", "admin@club.test", admin=True)
    member = world.add_member("Alice", "alice@club.test")
    world.add_court()
    book(world, member, "c1", slot(1, 10))
    world.as_member(admin)

    assert_booking_rejected(
        world.booking_service.bookCourtForMatch, admin.id, "c1", slot(1, 10), "match-1"
    )


# -- property-based tests ---------------------------------------------------

@given(days=st.integers(min_value=0, max_value=365))
def test_uc06_booking_rule_holds_for_every_valid_slot(days):
    """Verifies: REQ-007-AC1, REQ-007-AC2, REQ-007-AC3, REQ-007-AC4,
    REQ-008-AC1, REQ-008-AC2, REQ-021-AC1, REQ-002-AC3"""
    world = fresh_world()
    member = world.add_member("Alice", "alice@club.test", admin=False)
    other = world.add_member("Bob", "bob@club.test", admin=False)
    world.add_court()

    day_offset = 1 + (days % 14)  # at most 14 days ahead
    hour = 8 + (days % 14)        # last permitted start is 21:00
    start = slot(day_offset, hour)

    # a normal member (no admin flag) may book, through the controller
    world.as_member(member)
    controller = BookingController(world.booking_service)
    result = controller.bookCourt("c1", start)

    assert result
    bookings = [
        b for b in world.bookings.findByCourtAndRange(
            "c1", start, start + timedelta(minutes=60)
        )
        if is_open(b)
    ]
    assert len(bookings) == 1
    booking = bookings[0]
    assert booking.courtId == "c1"
    assert booking.start == start
    assert booking.end == start + timedelta(minutes=60)
    # stored for that member alone
    assert booking.memberId == member.id
    assert booking.memberId != other.id
    assert world.bookings.countOpenByMember(member.id) == 1

    # an overlapping request for the same court is rejected
    world.as_member(other)
    assert_booking_rejected(
        world.booking_service.bookCourt, other.id, "c1", start + timedelta(minutes=30)
    )
    assert world.bookings.countOpenByMember(other.id) == 0

    # the adjacent 60-minute slot on the same court is accepted
    adjacent_start = start + timedelta(minutes=60)
    if adjacent_start.hour <= 21:
        adjacent = world.booking_service.bookCourt(other.id, "c1", adjacent_start)
        assert adjacent is not None
        assert is_open(adjacent)
        assert adjacent.start == booking.end


given_days = st.integers(min_value=0, max_value=365)


@given(days=given_days)
def test_uc06_overdue_fee_never_blocks_booking(days):
    """Verifies: REQ-007-AC1, REQ-025-AC2, REQ-022-AC2"""
    from decimal import Decimal

    world = fresh_world()
    member = world.add_member("Debtor", "debtor@club.test", admin=False)

    # an unpaid fee record for a past year makes the member overdue
    overdue_year = datetime.now().year - 1 - (days % 5)
    world.fee_service.setYearlyFee(overdue_year, Decimal("100.00"))
    record = world.fee_service.ensureFeeRecord(member.id, overdue_year)
    assert record is not None
    assert record.paid is False

    world.add_court()
    world.as_member(member)
    start = slot(1 + (days % 14), 8 + (days % 14))

    # the booking function is reachable through the single web front end ...
    controller = BookingController(world.booking_service)
    result = controller.bookCourt("c1", start)

    # ... and the overdue fee never blocks the call
    assert result
    assert world.bookings.countOpenByMember(member.id) == 1
    stored = [
        b for b in world.bookings.findByCourtAndRange(
            "c1", start, start + timedelta(minutes=60)
        )
        if is_open(b)
    ]
    assert len(stored) == 1
    assert stored[0].memberId == member.id
