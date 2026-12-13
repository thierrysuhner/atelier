"""System tests for UC-03 "Change own password" (REQ-024).

The tests drive the deployed web front end over HTTP only: they log in with a
session cookie, submit the change-password form and check the answers.  Every
test creates its own member (with a random e-mail address) through the admin
member form, so no test depends on data another test left behind.
"""

import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import system_helpers as H  # noqa: E402
from system_helpers import SUCCESS, Browser  # noqa: E402


def test_system_uc03_change_password_new_password_logs_in(admin):
    """Verifies: UC-03, SC-04, REQ-024-AC1"""
    initial_password = H.unique("initial")
    new_password = H.unique("changed")
    email, _ = H.create_member(admin, "Alice Change", password=initial_password)

    browser, login_answer = H.login(email, initial_password)
    assert login_answer.status in SUCCESS, (
        "member login with the initial password should succeed, got %s: %s"
        % (login_answer.status, (login_answer.text or "")[:300])
    )
    assert browser.has_session_cookie(), "a successful login must create a session"

    page = browser.get("/password")
    assert page.status == 200, (
        "the logged-in member must get the change-password page, got %s: %s"
        % (page.status, (page.text or "")[:300])
    )
    assert "password" in page.text.lower()

    changed = H.post(browser, "/password", {"newPassword": new_password})
    assert changed.status in SUCCESS, (
        "changing the own password should succeed, got %s: %s"
        % (changed.status, (changed.text or "")[:300])
    )

    again, login_new = H.login(email, new_password)
    assert login_new.status in SUCCESS, (
        "logging in with the new password must succeed, got %s: %s"
        % (login_new.status, (login_new.text or "")[:300])
    )
    assert again.has_session_cookie()


def test_system_uc03_old_password_refused_after_change(admin):
    """Verifies: UC-03, REQ-024-AC2"""
    initial_password = H.unique("initial")
    new_password = H.unique("changed")
    email, _ = H.create_member(admin, "Bob Change", password=initial_password)

    browser, login_answer = H.login(email, initial_password)
    assert login_answer.status in SUCCESS

    changed = H.post(browser, "/password", {"newPassword": new_password})
    assert changed.status in SUCCESS, (
        "changing the own password should succeed, got %s: %s"
        % (changed.status, (changed.text or "")[:300])
    )

    fresh, refused = H.login(email, initial_password)
    assert refused.status in H.LOGIN_REFUSED, (
        "logging in with the old password must be refused, got %s: %s"
        % (refused.status, (refused.text or "")[:300])
    )
    assert not fresh.has_session_cookie(), "a refused login must not create a session"


def test_system_uc03_admin_changes_own_password(admin):
    """Verifies: UC-03, REQ-024-AC1"""
    initial_password = H.unique("initial")
    new_password = H.unique("adminchanged")
    email, _ = H.create_member(
        admin, "Ann Admin", password=initial_password, admin_flag=True
    )

    browser, login_answer = H.login(email, initial_password)
    assert login_answer.status in SUCCESS

    changed = H.post(browser, "/password", {"newPassword": new_password})
    assert changed.status in SUCCESS, (
        "an admin changing the own password should succeed, got %s: %s"
        % (changed.status, (changed.text or "")[:300])
    )

    fresh, login_new = H.login(email, new_password)
    assert login_new.status in SUCCESS
    assert fresh.has_session_cookie()


def test_system_uc03_empty_new_password_rejected(admin):
    """Verifies: UC-03, REQ-024-AC1"""
    initial_password = H.unique("initial")
    email, _ = H.create_member(admin, "Cara Empty", password=initial_password)

    browser, login_answer = H.login(email, initial_password)
    assert login_answer.status in SUCCESS

    answer = H.post(browser, "/password", {"newPassword": ""})
    assert answer.status == 400, (
        "an empty new password must be rejected with 400, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )

    # the unchanged password still works
    fresh, again = H.login(email, initial_password)
    assert again.status in SUCCESS
    assert fresh.has_session_cookie()


def test_system_uc03_change_password_requires_login():
    """Verifies: UC-03, REQ-024-AC1"""
    visitor = Browser()

    answer = H.post(visitor, "/password", {"newPassword": "whatever-" + uuid.uuid4().hex[:8]})
    assert answer.status in H.DENIED, (
        "POST /password without a session must be refused, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
    assert not visitor.has_session_cookie()
