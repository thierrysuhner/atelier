"""System tests for UC-07 "Cancel a booking" (REQ-009).

A member cancels an own future booking through the web front end; the slot
becomes bookable again.  A booking of another member may not be cancelled.
Every test creates its own court, members and slot, so bookings never collide.
"""

import os
import sys
import uuid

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
    return browser


def test_system_uc07_member_cancels_own_future_booking(admin):
    """Verifies: UC-07, SC-08, REQ-009-AC1"""
    court = H.create_court(admin, "tennis")
    member = _member(admin, "Cancelling Member")
    start = H.future_slot(2, 16)

    booked = H.book(member, court, start)
    assert booked.status in SUCCESS, (
        "the member must be able to book the slot first, got %s: %s"
        % (booked.status, (booked.text or "")[:300])
    )
    ident = H.booking_id(member, booked)
    assert ident, "the booking just made must be identifiable in the pages of the member"

    cancelled = H.post(member, "/bookings/%s/cancel" % ident, {})
    assert cancelled.status in SUCCESS, (
        "cancelling an own future booking must succeed, got %s: %s"
        % (cancelled.status, (cancelled.text or "")[:300])
    )

    # the booking no longer counts as open: the slot can be taken again
    other = _member(admin, "Replacing Member")
    again = H.book(other, court, start)
    assert again.status in SUCCESS, (
        "after the cancellation the court slot must be bookable again, got %s: %s"
        % (again.status, (again.text or "")[:300])
    )


def test_system_uc07_member_cannot_cancel_another_members_booking(admin):
    """Verifies: UC-07, REQ-009-AC1"""
    court = H.create_court(admin, "tennis")
    owner = _member(admin, "Owner Member")
    intruder = _member(admin, "Intruder Member")
    start = H.future_slot(3, 17)

    booked = H.book(owner, court, start)
    assert booked.status in SUCCESS, (
        "the owner must be able to book the slot, got %s: %s"
        % (booked.status, (booked.text or "")[:300])
    )
    ident = H.booking_id(owner, booked)
    assert ident, "the booking just made must be identifiable in the pages of the member"

    answer = H.post(intruder, "/bookings/%s/cancel" % ident, {})
    assert answer.status == 403, (
        "a member must not cancel the booking of another member; 403 expected, "
        "got %s: %s" % (answer.status, (answer.text or "")[:300])
    )

    # the owner's booking is still there
    other = _member(admin, "Third Member")
    still_taken = H.book(other, court, start)
    assert still_taken.status == 409, (
        "the refused cancellation must leave the booking in place, got %s: %s"
        % (still_taken.status, (still_taken.text or "")[:300])
    )


def test_system_uc07_cancelling_unknown_booking_not_found(admin):
    """Verifies: UC-07, REQ-009-AC1"""
    member = _member(admin, "Lost Booking Member")

    answer = H.post(member, "/bookings/does-not-exist-%s/cancel" % "0" * 8, {})
    assert answer.status == 404, (
        "cancelling a booking that doesn't exist must answer 404, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc07_member_views_and_cancels_own_booking_from_my_bookings(admin):
    """Verifies: UC-07, SC-19, REQ-028-AC1, REQ-028-AC2, REQ-028-AC3"""
    court_name = "My Bookings Court %s" % uuid.uuid4().hex[:8]
    court = H.create_court(admin, "tennis", name=court_name)
    member = _member(admin, "My Bookings Member")
    start = H.future_slot(2, 15)

    booked = H.book(member, court, start)
    assert booked.status in SUCCESS, (
        "the member must be able to book the slot first, got %s: %s"
        % (booked.status, (booked.text or "")[:300])
    )
    ident = H.booking_id(member, booked)
    assert ident, "the booking just made must be identifiable in the pages of the member"

    # 'My bookings' lists only the member's own open bookings, each entry with
    # the court name, start and end, and a Cancel action.  It is a section of
    # the one web front end, so the app page and the section route are both
    # read; the page that lists the booking is the member's list.
    def my_bookings(browser):
        answers = [(path, browser.get(path)) for path in ("/bookings/new", "/")]
        for path, answer in answers:
            assert answer.status == 200, (
                "the member must reach 'My bookings' (%s), got %s: %s"
                % (path, answer.status, (answer.text or "")[:300])
            )
        return [(path, answer.text or "") for path, answer in answers]

    pages = my_bookings(member)
    listing = [(path, text) for path, text in pages if ident in text]
    assert listing, (
        "'My bookings' must list the member's own open booking with a Cancel "
        "action, the booking %r is missing from %s"
        % (ident, [(path, text[:600]) for path, text in pages])
    )
    _, text = listing[0]
    assert court_name in text, (
        "a 'My bookings' entry must show the court name %r, got %s"
        % (court_name, text[:600])
    )
    begin_time = start.split("T")[-1][:5]
    end_time = "%02d:00" % (int(begin_time[:2]) + 1)
    assert begin_time in text, (
        "a 'My bookings' entry must show the start %r, got %s"
        % (begin_time, text[:600])
    )
    assert end_time in text, (
        "a 'My bookings' entry must show the end %r, got %s"
        % (end_time, text[:600])
    )

    # pressing Cancel cancels the future booking; it no longer counts as open
    cancelled = H.post(member, "/bookings/%s/cancel" % ident, {})
    assert cancelled.status in SUCCESS, (
        "cancelling an own future booking from 'My bookings' must succeed, got "
        "%s: %s" % (cancelled.status, (cancelled.text or "")[:300])
    )

    after = my_bookings(member)
    assert all(ident not in text for _, text in after), (
        "a cancelled booking must no longer be listed as an open entry in 'My "
        "bookings', got %s"
        % [(path, text[:600]) for path, text in after]
    )

    # the slot is free again, so the cancellation really stopped it counting
    other = _member(admin, "My Bookings Replacer")
    again = H.book(other, court, start)
    assert again.status in SUCCESS, (
        "after the cancellation the court slot must be bookable again, got %s: %s"
        % (again.status, (again.text or "")[:300])
    )


def test_system_uc07_visitor_cannot_cancel(admin):
    """Verifies: UC-07, REQ-009-AC1"""
    court = H.create_court(admin, "tennis")
    owner = _member(admin, "Visitor Target Owner")
    booked = H.book(owner, court, H.future_slot(6, 19))
    assert booked.status in SUCCESS, (
        "the owner must be able to book the slot, got %s: %s"
        % (booked.status, (booked.text or "")[:300])
    )
    ident = H.booking_id(owner, booked)
    assert ident, "the booking just made must be identifiable in the pages of the member"

    answer = H.post(H.Browser(), "/bookings/%s/cancel" % ident, {})
    assert answer.status in H.DENIED, (
        "a visitor without a login must not cancel an existing booking, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
