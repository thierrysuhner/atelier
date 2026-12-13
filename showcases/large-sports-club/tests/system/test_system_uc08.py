"""System tests for UC-08 "Book a court for a club match" (REQ-010).

An admin books a court for a club match through the web front end; the booking
is subject to the same no-overlap rule as a member booking.  Each test creates
its own court, teams and match.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import system_helpers as H  # noqa: E402
from system_helpers import SUCCESS  # noqa: E402


def _match(admin, sport="tennis"):
    court = H.create_court(admin, sport)
    home = H.create_team(admin, H.unique("Home " + sport), sport)
    away = H.create_team(admin, H.unique("Away " + sport), sport)
    match = H.schedule_match(admin, home, away, court, sport)
    return match, court


def test_system_uc08_admin_books_court_for_club_match(admin):
    """Verifies: UC-08, SC-09, REQ-010-AC1"""
    match, court = _match(admin)
    start = H.future_slot(6, 14)

    answer = H.post(
        admin, "/matches/%s/booking" % match, {"courtId": court, "start": start}
    )
    assert answer.status in SUCCESS, (
        "an admin booking a free court slot for a club match must be stored, "
        "got %s: %s" % (answer.status, (answer.text or "")[:300])
    )

    # the club booking occupies the slot like any other booking
    email, password = H.create_member(admin, "Club Match Neighbour")
    member, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS
    taken = H.book(member, court, start)
    assert taken.status == 409, (
        "the slot booked for the club match must be unavailable to a member, "
        "got %s: %s" % (taken.status, (taken.text or "")[:300])
    )


def test_system_uc08_admin_match_booking_overlap_rejected(admin):
    """Verifies: UC-08, REQ-010-AC2, REQ-008-AC1"""
    match, court = _match(admin)
    start = H.future_slot(6, 15)

    email, password = H.create_member(admin, "Earlier Member")
    member, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS
    booked = H.book(member, court, start)
    assert booked.status in SUCCESS, (
        "the member booking at %s must be accepted first, got %s: %s"
        % (start, booked.status, (booked.text or "")[:300])
    )

    answer = H.post(
        admin, "/matches/%s/booking" % match, {"courtId": court, "start": start}
    )
    assert answer.status == 409, (
        "an admin booking overlapping an existing booking of the same court "
        "must be rejected with 409, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc08_normal_member_cannot_book_for_a_match(admin):
    """Verifies: UC-08, REQ-002-AC1"""
    match, court = _match(admin)
    email, password = H.create_member(admin, "Match Booking Intruder")
    member, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS

    answer = H.post(
        member, "/matches/%s/booking" % match, {"courtId": court, "start": H.future_slot(6, 16)}
    )
    assert answer.status in (401, 403), (
        "a normal member must not book a court for a club match, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc08_match_booking_for_unknown_match_not_found(admin):
    """Verifies: UC-08, REQ-010-AC1"""
    court = H.create_court(admin, "tennis")
    answer = H.post(
        admin,
        "/matches/does-not-exist-%s/booking" % "0" * 8,
        {"courtId": court, "start": H.future_slot(6, 17)},
    )
    assert answer.status == 404, (
        "booking a court for a match that doesn't exist must answer 404, got "
        "%s: %s" % (answer.status, (answer.text or "")[:300])
    )
