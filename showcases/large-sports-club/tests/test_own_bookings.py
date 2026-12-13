"""A member's own bookings (REQ-028, REQ-007-AC4, REQ-009-AC1).

'My bookings' lists only the logged-in member's own open bookings with court
name, start and end, and a future booking can be cancelled from that list.
"""

from datetime import datetime, timedelta

from booking_controller import BookingController

from conftest import is_open, slot


def _value(obj, *names):
    """A field of a listed booking, whether it is a dict or an object."""
    if isinstance(obj, dict):
        lowered = {str(key).lower(): value for key, value in obj.items()}
        for name in names:
            if name.lower() in lowered:
                return lowered[name.lower()]
        return None
    for name in names:
        value = getattr(obj, name, None)
        if value is not None:
            return value
    return None


def _same_time(value, expected):
    if value == expected:
        return True
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "")) == expected
        except ValueError:
            return False
    return False


def _book(world, member, court_id, start):
    world.as_member(member)
    return world.booking_service.bookCourt(member.id, court_id, start)


def _my_bookings(world, member):
    world.as_member(member)
    return BookingController(world.booking_service).listMyBookings()


def test_uc07_my_bookings_show_court_name_start_and_end(world):
    """Verifies: REQ-028-AC1, REQ-007-AC4"""
    alice = world.add_member("Alice", "alice@club.test")
    world.add_court(court_id="c1", name="Centre Court", sport="tennis")
    start = slot(2, 10)

    booking = _book(world, alice, "c1", start)
    assert booking.memberId == alice.id, "the booking must be for the member alone"

    mine = _my_bookings(world, alice)
    assert len(mine) == 1, (
        "the member has exactly one open booking, got %r" % (mine,)
    )
    entry = mine[0]
    assert _value(entry, "courtName", "name") == "Centre Court", (
        "a 'My bookings' entry must show the court name, got %r" % (entry,)
    )
    assert _same_time(_value(entry, "start", "startTime"), start), (
        "a 'My bookings' entry must show the start, got %r" % (entry,)
    )
    assert _same_time(
        _value(entry, "end", "endTime"), start + timedelta(minutes=60)
    ), "a 'My bookings' entry must show the end, got %r" % (entry,)


def test_uc07_my_bookings_return_only_the_members_own_open_bookings(world):
    """Verifies: REQ-028-AC3, REQ-007-AC4"""
    alice = world.add_member("Alice", "alice@club.test")
    bob = world.add_member("Bob", "bob@club.test")
    world.add_court(court_id="alice-court", name="Alice Court", sport="tennis")
    world.add_court(court_id="bob-court", name="Bob Court", sport="tennis")

    _book(world, alice, "alice-court", slot(2, 10))
    _book(world, bob, "bob-court", slot(2, 11))

    mine = _my_bookings(world, alice)

    names = [_value(entry, "courtName", "name") for entry in mine]
    assert "Alice Court" in names, (
        "the member's own open booking must be listed, got %r" % (mine,)
    )
    assert "Bob Court" not in names, (
        "the own-bookings list must not show another member's booking, got %r"
        % (mine,)
    )
    assert len(mine) == 1, (
        "only the logged-in member's own open bookings are returned, got %r"
        % (mine,)
    )


def test_uc07_cancel_from_my_bookings_removes_the_future_booking(world):
    """Verifies: REQ-028-AC2, REQ-009-AC1"""
    alice = world.add_member("Alice", "alice@club.test")
    world.add_court(court_id="c1", name="Centre Court", sport="tennis")
    start = slot(2, 10)

    booking = _book(world, alice, "c1", start)
    assert is_open(booking)

    world.as_member(alice)
    controller = BookingController(world.booking_service)
    listed = controller.listMyBookings()
    assert listed, "the future booking must be listed before it is cancelled"

    assert controller.cancelBooking(booking.id) is True, (
        "cancelling a future booking from 'My bookings' must succeed"
    )

    world.as_member(alice)
    assert controller.listMyBookings() == [], (
        "a cancelled future booking must no longer be listed as open"
    )
    assert world.bookings.countOpenByMember(alice.id) == 0, (
        "a cancelled booking must no longer count as open"
    )
