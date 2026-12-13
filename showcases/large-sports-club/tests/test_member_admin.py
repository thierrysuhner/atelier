"""Admin member management, stored member data and member deletion
(REQ-003, REQ-004, REQ-027) - scenarios SC-02 and SC-03."""

from datetime import datetime, timedelta

from booking import Booking
from member_admin_controller import MemberAdminController
from member_admin_service import MemberAdminService

from conftest import is_cancelled, is_open, slot


def test_uc02_created_member_record_holds_required_fields(world):
    """Verifies: REQ-003-AC1"""
    member = world.add_member("Alice", "alice@club.test", "secret")

    stored = world.members.findById(member.id)

    assert stored is not None
    assert stored.name == "Alice"
    assert stored.email == "alice@club.test"
    assert stored.password
    assert stored.adminFlag is False
    assert stored.feeStatus is not None


def test_uc02_member_listing_never_exposes_the_password(world):
    """Verifies: REQ-003-AC2"""
    world.add_member("Alice", "alice@club.test", "secret")
    world.add_member("Bob", "bob@club.test", "secret", admin=True)

    listed = world.member_admin.listMembers()

    assert len(listed) == 2
    for entry in listed:
        if isinstance(entry, dict):
            assert "password" not in entry
            for value in entry.values():
                assert "secret" != value
        else:
            as_dict = vars(entry) if hasattr(entry, "__dict__") else {}
            assert "password" not in as_dict


def test_uc02_admin_creates_member_through_controller(world):
    """Verifies: REQ-004-AC1, SC-03"""
    controller = MemberAdminController(world.member_admin)

    result = controller.createMember("Eve", "eve@club.test", "initial", False)

    assert result
    assert world.members.findByEmail("eve@club.test") is not None


def test_uc02_admin_creates_member_and_fee_record_for_current_year(world):
    """Verifies: SC-03"""
    member = world.add_member("Eve", "eve@club.test", "initial")

    record = world.fee_service.getFeeRecord(member.id, datetime.now().year)

    assert record is not None
    assert record.memberId == member.id


def test_uc02_admin_edits_member_and_change_is_stored(world):
    """Verifies: REQ-004-AC1"""
    member = world.add_member("Alice", "alice@club.test", "secret")

    updated = world.member_admin.updateMember(
        member.id, "Alice Cooper", "alice.cooper@club.test", True
    )

    assert updated.name == "Alice Cooper"
    stored = world.members.findById(member.id)
    assert stored.name == "Alice Cooper"
    assert stored.email == "alice.cooper@club.test"
    assert stored.adminFlag is True


def test_uc02_admin_sets_and_clears_admin_flag(world):
    """Verifies: REQ-004-AC2"""
    member = world.add_member("Alice", "alice@club.test", "secret", admin=False)

    assert world.member_admin.setAdminFlag(member.id, True) is True
    assert world.members.findById(member.id).adminFlag is True
    assert world.member_admin.setAdminFlag(member.id, False) is True
    assert world.members.findById(member.id).adminFlag is False


def test_uc02_admin_deletes_member_and_cancels_future_bookings(world):
    """Verifies: REQ-027-AC1, SC-02"""
    member = world.add_member("Alice", "alice@club.test", "secret")
    world.add_court()
    booking = world.booking_service.bookCourt(member.id, "c1", slot(2, 10))
    assert is_open(booking)

    controller = MemberAdminController(world.member_admin)
    assert controller.deleteMember(member.id) is True

    cancelled = world.bookings.findById(booking.id)
    assert cancelled is None or is_cancelled(cancelled)


def test_uc02_court_slot_of_deleted_member_becomes_bookable_again(world):
    """Verifies: REQ-027-AC1"""
    alice = world.add_member("Alice", "alice@club.test", "secret")
    bob = world.add_member("Bob", "bob@club.test", "secret")
    world.add_court()
    start = slot(2, 10)
    world.booking_service.bookCourt(alice.id, "c1", start)

    world.member_admin.deleteMember(alice.id)

    again = world.booking_service.bookCourt(bob.id, "c1", start)
    assert again is not None
    assert is_open(again)


def test_uc02_deleted_member_not_in_member_list(world):
    """Verifies: REQ-027-AC2"""
    keep = world.add_member("Alice", "alice@club.test", "secret")
    gone = world.add_member("Bob", "bob@club.test", "secret")

    world.member_admin.deleteMember(gone.id)

    listed = world.member_admin.listMembers()
    names = set()
    for entry in listed:
        if isinstance(entry, dict):
            names.add(entry.get("name"))
        else:
            names.add(getattr(entry, "name", None))
    assert "Alice" in names
    assert "Bob" not in names
