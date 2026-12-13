"""System tests for UC-06 "Book a court" (REQ-007, REQ-008, REQ-025).

A member books a free 60-minute slot through the booking form over HTTP: the
slot must lie entirely inside 08:00-22:00 (last start 21:00), at most 14 days
ahead, the member holds at most 3 open bookings, the court must be free and an
overdue fee must not block the booking.  Every test creates its own court and
its own members, so slots never collide with another test.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import system_helpers as H  # noqa: E402
from system_helpers import SUCCESS  # noqa: E402


def _member(admin, name):
    email, password = H.create_member(admin, name)
    browser, answer = H.login(email, password)
    assert answer.status in SUCCESS, (
        "the member %r should log in, got %s: %s"
        % (name, answer.status, (answer.text or "")[:300])
    )
    return browser, email


def test_system_uc06_member_books_a_free_slot(admin):
    """Verifies: UC-06, SC-07, ACT-01, REQ-007-AC1, REQ-007-AC4"""
    court = H.create_court(admin, "tennis")
    member, email = _member(admin, "Booking Member")

    start = H.future_slot(2, 10)
    answer = H.book(member, court, start)
    assert answer.status in SUCCESS, (
        "booking a free 60-minute slot at %s two days ahead must be stored, got "
        "%s: %s" % (start, answer.status, (answer.text or "")[:300])
    )

    # the booking is for that member alone: another member cannot take the slot
    other, other_email = _member(admin, "Second Member")
    taken = H.book(other, court, start)
    assert taken.status == 409, (
        "the slot booked for the first member must be reported as unavailable "
        "to another member with 409, got %s: %s"
        % (taken.status, (taken.text or "")[:300])
    )


def test_system_uc06_fourth_open_booking_rejected(admin):
    """Verifies: UC-06, REQ-007-AC2"""
    court = H.create_court(admin, "tennis")
    member, _ = _member(admin, "Three Booking Member")

    for hour in (8, 9, 10):
        start = H.future_slot(2, hour)
        answer = H.book(member, court, start)
        assert answer.status in SUCCESS, (
            "open booking %d of 3 at %s must be accepted, got %s: %s"
            % (hour - 7, start, answer.status, (answer.text or "")[:300])
        )

    fourth = H.book(member, court, H.future_slot(2, 11))
    assert fourth.status >= 400, (
        "a member who already holds 3 open bookings must not get a fourth, got "
        "%s: %s" % (fourth.status, (fourth.text or "")[:300])
    )


def test_system_uc06_slot_before_opening_rejected(admin):
    """Verifies: UC-06, REQ-007-AC3, ACT-01"""
    court = H.create_court(admin, "tennis")
    member, _ = _member(admin, "Early Member")

    answer = H.book(member, court, H.future_slot(2, 6))
    assert answer.status == 400, (
        "a slot starting before 08:00 must be rejected with 400, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc06_slot_ending_after_closing_rejected(admin):
    """Verifies: UC-06, REQ-007-AC3, ACT-01"""
    court = H.create_court(admin, "tennis")
    member, _ = _member(admin, "Late Member")

    answer = H.book(member, court, H.future_slot(2, 22))
    assert answer.status == 400, (
        "a 60-minute slot starting at 22:00 does not lie inside 08:00-22:00 and "
        "must be rejected with 400, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc06_slot_more_than_14_days_ahead_rejected(admin):
    """Verifies: UC-06, REQ-007-AC3"""
    court = H.create_court(admin, "tennis")
    member, _ = _member(admin, "Far Member")

    answer = H.book(member, court, H.future_slot(15, 10))
    assert answer.status == 400, (
        "a slot more than 14 days ahead must be rejected with 400, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc06_overlapping_slot_on_same_court_rejected(admin):
    """Verifies: UC-06, REQ-008-AC1"""
    court = H.create_court(admin, "tennis")
    first, _ = _member(admin, "First Slot Member")
    second, _ = _member(admin, "Overlap Member")

    start = H.future_slot(3, 15)
    booked = H.book(first, court, start)
    assert booked.status in SUCCESS, (
        "the first booking at %s must be accepted, got %s: %s"
        % (start, booked.status, (booked.text or "")[:300])
    )

    overlap = H.book(second, court, start)
    assert overlap.status == 409, (
        "a booking overlapping an existing booking of the same court must be "
        "rejected with 409, got %s: %s"
        % (overlap.status, (overlap.text or "")[:300])
    )


def test_system_uc06_adjacent_slots_on_same_court_both_accepted(admin):
    """Verifies: UC-06, REQ-008-AC2"""
    court = H.create_court(admin, "tennis")
    first, _ = _member(admin, "Adjacent One")
    second, _ = _member(admin, "Adjacent Two")

    early = H.future_slot(4, 10)
    late = H.future_slot(4, 11)
    answer_early = H.book(first, court, early)
    assert answer_early.status in SUCCESS, (
        "the slot at %s must be accepted, got %s: %s"
        % (early, answer_early.status, (answer_early.text or "")[:300])
    )
    answer_late = H.book(second, court, late)
    assert answer_late.status in SUCCESS, (
        "the adjacent slot at %s must be accepted as well, got %s: %s"
        % (late, answer_late.status, (answer_late.text or "")[:300])
    )


def test_system_uc06_overdue_fee_does_not_block_booking(admin):
    """Verifies: UC-06, REQ-025-AC1, REQ-025-AC2"""
    court = H.create_court(admin, "tennis")
    member, email = _member(admin, "Overdue Fee Member")

    # the fee of a freshly created member is open: nothing has marked it paid
    ident = H.member_id(admin, email)
    assert ident, "the member list must identify the created member"

    page = member.get("/bookings/new")
    assert page.status == 200, (
        "the booking function must be available to a member whose fee is open, "
        "got %s: %s" % (page.status, (page.text or "")[:300])
    )

    answer = H.book(member, court, H.future_slot(5, 12))
    assert answer.status in SUCCESS, (
        "an overdue yearly fee must not block a booking inside the booking "
        "rules, got %s: %s" % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc06_visitor_cannot_book(admin):
    """Verifies: UC-06, REQ-007-AC1"""
    court = H.create_court(admin, "tennis")

    answer = H.book(H.Browser(), court, H.future_slot(2, 13))
    assert answer.status in H.DENIED, (
        "a visitor without a login must not book, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
