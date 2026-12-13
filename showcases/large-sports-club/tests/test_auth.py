"""Login, roles, password and admin-created accounts (REQ-001, REQ-002,
REQ-023, REQ-024) - scenarios SC-01 and SC-04."""

import pytest

import auth_service
from auth_controller import AuthController
from auth_service import AuthService

from conftest import assert_login_refused, slot


def test_uc01_member_login_with_valid_credentials(world):
    """Verifies: REQ-001-AC1, SC-01"""
    world.add_member("Alice", "alice@club.test", "secret")
    auth = AuthService(world.members)

    result = auth.login("alice@club.test", "secret")

    assert result
    session = auth_service.get_current_session()
    assert session is not None


def test_uc01_login_with_invalid_password_refused(world):
    """Verifies: REQ-001-AC2"""
    world.add_member("Alice", "alice@club.test", "secret")
    world.clear_session()
    auth = AuthService(world.members)

    assert_login_refused(auth, "alice@club.test", "wrong-password")
    assert auth_service.get_current_session() is None


def test_uc01_login_with_unknown_email_refused(world):
    """Verifies: REQ-001-AC2"""
    world.clear_session()
    auth = AuthService(world.members)

    assert_login_refused(auth, "nobody@club.test", "secret")
    assert auth_service.get_current_session() is None


def test_uc01_login_through_controller(world):
    """Verifies: REQ-001-AC1, SC-01"""
    world.add_member("Alice", "alice@club.test", "secret")
    controller = AuthController(AuthService(world.members))

    result = controller.login("alice@club.test", "secret")

    assert isinstance(result, dict)
    assert result


def test_uc02_normal_member_has_no_admin_rights_after_login(world):
    """Verifies: REQ-002-AC1, REQ-002-AC2, SC-01"""
    world.add_member("Bob", "bob@club.test", "secret", admin=False)
    auth = AuthService(world.members)

    result = auth.login("bob@club.test", "secret")

    assert result
    assert not result.get("adminFlag", auth_service.get_current_session().get("adminFlag"))


def test_uc02_non_admin_session_is_denied_admin_access(world):
    """Verifies: REQ-002-AC1"""
    member = world.add_member("Bob", "bob@club.test", "secret", admin=False)
    auth_service.set_current_session(
        auth_service.create_session(member.id, False, member.name)
    )

    with pytest.raises(Exception):
        auth_service.require_admin()


def test_uc02_admin_flag_set_then_login_gives_admin_rights(world):
    """Verifies: REQ-002-AC2, REQ-004-AC2"""
    member = world.add_member("Carol", "carol@club.test", "secret", admin=False)
    world.member_admin.setAdminFlag(member.id, True)
    auth = AuthService(world.members)

    result = auth.login("carol@club.test", "secret")

    assert result
    assert result.get("adminFlag") is True
    auth_service.set_current_session(
        auth_service.create_session(member.id, True, member.name)
    )
    auth_service.require_admin()  # must not raise


def test_uc02_normal_member_may_view_scoreboard_and_book(world):
    """Verifies: REQ-002-AC3"""
    member = world.add_member("Bob", "bob@club.test", "secret", admin=False)
    world.add_court()
    auth_service.set_current_session(
        auth_service.create_session(member.id, False, member.name)
    )

    # viewing live scores needs no admin rights
    scoreboard = world.score_service.getScoreboard()
    assert scoreboard is not None
    # booking a court needs no admin rights either
    booking = world.booking_service.bookCourt(member.id, "c1", slot(1, 10))
    assert booking is not None


def test_uc03_member_changes_password_then_new_password_works(world):
    """Verifies: REQ-024-AC1, SC-04"""
    member = world.add_member("Alice", "alice@club.test", "old-pass")
    auth_service.set_current_session(
        auth_service.create_session(member.id, False, member.name)
    )
    controller = AuthController(AuthService(world.members))

    assert controller.changePassword("new-pass")

    result = AuthService(world.members).login("alice@club.test", "new-pass")
    assert result


def test_uc03_old_password_refused_after_change(world):
    """Verifies: REQ-024-AC2"""
    member = world.add_member("Alice", "alice@club.test", "old-pass")
    AuthService(world.members).changePassword(member.id, "new-pass")

    assert_login_refused(AuthService(world.members), "alice@club.test", "old-pass")


def test_uc02_admin_creates_member_with_initial_password_that_can_log_in(world):
    """Verifies: REQ-023-AC1, SC-03"""
    world.add_member("Dora", "dora@club.test", "initial-123")

    result = AuthService(world.members).login("dora@club.test", "initial-123")

    assert result


def test_uc02_no_member_account_without_admin_creation(world):
    """Verifies: REQ-023-AC2"""
    assert world.members.findAll() == []
    world.clear_session()
    assert_login_refused(AuthService(world.members), "ghost@club.test", "whatever")
