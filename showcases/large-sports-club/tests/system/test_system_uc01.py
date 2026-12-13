"""System tests for UC-01 "Log in" (REQ-001, REQ-002).

Every test drives the deployed web front end over HTTP: visitors and members
open pages and submit the login form, and the answers are checked.  Members
used by a test are created through the admin member form with a random e-mail
address, so nothing depends on data another test left behind.
"""

import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import system_helpers as H  # noqa: E402
from system_helpers import DENIED, SUCCESS, Browser  # noqa: E402


def test_system_uc01_login_page_shows_credential_form():
    """Verifies: UC-01, SC-01, REQ-001, REQ-022-AC2"""
    visitor = Browser()

    answer = visitor.get("/login")
    assert answer.status == 200, (
        "a visitor must get the login page, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
    page = answer.text
    assert 'type="password"' in page, "the login page must offer a password field"
    assert 'name="email"' in page or "loginEmail" in page or 'name="password"' in page, (
        "the login page must offer the e-mail field of the credential form"
    )


def test_system_uc01_member_logs_in_with_email_and_password(admin):
    """Verifies: UC-01, SC-01, REQ-001-AC1, REQ-022-AC2"""
    email, password = H.create_member(admin, "Login Member")

    browser, answer = H.login(email, password)
    assert answer.status in SUCCESS, (
        "logging in with a valid e-mail address and password must succeed, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
    assert browser.has_session_cookie(), "a successful login must create a session"

    # the session really is the member's: a logged-in member may change the
    # own password (an anonymous browser is refused with 401)
    new_password = H.unique("afterlogin")
    changed = H.post(browser, "/password", {"newPassword": new_password})
    assert changed.status in SUCCESS, (
        "the session created by the login must allow the member to act, got %s: %s"
        % (changed.status, (changed.text or "")[:300])
    )


def test_system_uc01_wrong_password_refused(admin):
    """Verifies: UC-01, REQ-001-AC2"""
    email, password = H.create_member(admin, "Wrong Password")

    browser, answer = H.login(email, "not-the-password-" + uuid.uuid4().hex[:8])
    assert answer.status in H.LOGIN_REFUSED, (
        "a wrong password must be refused, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
    assert not browser.has_session_cookie(), "a refused login must not create a session"

    # the member's real password still works, so only the guess was refused
    good, good_answer = H.login(email, password)
    assert good_answer.status in SUCCESS
    assert good.has_session_cookie()


def test_system_uc01_unknown_email_refused():
    """Verifies: UC-01, REQ-001-AC2"""
    browser, answer = H.login(
        "nobody.%s@club.test" % uuid.uuid4().hex[:10], "whatever-123"
    )
    assert answer.status in H.LOGIN_REFUSED, (
        "an unknown e-mail address must be refused, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
    assert not browser.has_session_cookie(), "a refused login must not create a session"


def test_system_uc01_empty_credentials_rejected():
    """Verifies: UC-01, REQ-001-AC2"""
    browser = Browser()
    answer = H.post(browser, "/login", {"email": "", "password": ""})
    assert answer.status == 400, (
        "an empty e-mail address and password must be rejected with 400, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
    assert not browser.has_session_cookie()


def test_system_uc01_normal_member_is_denied_member_management(admin):
    """Verifies: UC-01, REQ-002-AC1"""
    email, password = H.create_member(admin, "Plain Login Member")

    browser, answer = H.login(email, password)
    assert answer.status in SUCCESS

    answer = browser.get("/members")
    assert answer.status == 403, (
        "a member without the admin flag must not reach member management "
        "(403), got %s: %s" % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc01_admin_reaches_member_management(admin):
    """Verifies: UC-01, REQ-002-AC2, REQ-001-AC1"""
    answer = admin.get("/members")
    assert answer.status == 200, (
        "a logged-in admin must reach the member list, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc01_visitor_cannot_reach_member_management():
    """Verifies: UC-01, REQ-002-AC1"""
    answer = Browser().get("/members")
    assert answer.status in DENIED, (
        "a visitor without a login must not reach member management; the "
        "answer must be a denial (401 or 403), got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
    assert "log" in (answer.text or "").lower(), (
        "the denial must tell the visitor to log in, got %s"
        % (answer.text or "")[:300]
    )
