"""Scheduling a club match reserves its 60-minute court slot (REQ-010).

Scheduling a match books the court for the match's slot, under the same
no-overlap rule as a member booking: a slot that is already booked is refused.
"""

from datetime import timedelta

from conftest import ADMIN_ID, is_open, slot, status_of


def _teams(world, prefix="Team"):
    home = world.add_team(name=prefix + " Home", sport="tennis")
    away = world.add_team(name=prefix + " Away", sport="tennis")
    return home, away


def test_uc09_scheduling_a_match_reserves_its_court_slot(world):
    """Verifies: REQ-010-AC3, REQ-011-AC1"""
    world.add_court(court_id="c1", name="Court 1", sport="tennis")
    home, away = _teams(world)
    when = slot(5, 10)

    match = world.match_service.scheduleMatch(
        ADMIN_ID, when, "tennis", home.id, away.id, "c1"
    )
    assert match is not None
    assert status_of(match) == "SCHEDULED"

    bookings = [
        booking
        for booking in world.bookings.findByCourtAndRange(
            "c1", when, when + timedelta(minutes=60)
        )
        if is_open(booking)
    ]
    assert len(bookings) == 1, (
        "scheduling a match must book the court for its slot, got %r" % (bookings,)
    )
    booking = bookings[0]
    assert booking.courtId == "c1"
    assert booking.start == when
    assert booking.end == when + timedelta(minutes=60)
    assert booking.matchId == match.id, (
        "the reserved court booking must belong to the scheduled match"
    )


def test_uc09_match_is_refused_when_its_court_slot_is_taken(world):
    """Verifies: REQ-010-AC3, REQ-010-AC2"""
    world.add_court(court_id="c1", name="Court 1", sport="tennis")
    home, away = _teams(world, "First")
    when = slot(5, 10)

    first = world.match_service.scheduleMatch(
        ADMIN_ID, when, "tennis", home.id, away.id, "c1"
    )
    assert first is not None

    home2, away2 = _teams(world, "Second")
    second = None
    try:
        second = world.match_service.scheduleMatch(
            ADMIN_ID, when, "tennis", home2.id, away2.id, "c1"
        )
    except Exception:  # noqa: BLE001 - refusing may raise
        second = None

    if second is not None:
        assert status_of(second) != "SCHEDULED", (
            "a match whose court slot is already booked must be refused, got %r"
            % (second,)
        )

    same_slot = [
        match
        for match in world.matches.findAll()
        if match.courtId == "c1" and match.dateTime == when
    ]
    assert len(same_slot) == 1, (
        "the refused match must not be stored, got %r" % (same_slot,)
    )
    open_bookings = [
        booking
        for booking in world.bookings.findByCourtAndRange(
            "c1", when, when + timedelta(minutes=60)
        )
        if is_open(booking)
    ]
    assert len(open_bookings) == 1, (
        "the taken slot must keep exactly its one open booking, got %r"
        % (open_bookings,)
    )
