"""System tests for UC-02 "Manage members" (REQ-003, REQ-004, REQ-023, REQ-027).

The admin forms are submitted over HTTP and the answers are checked: what the
member list shows, whether a created account can log in, and what happens to a
deleted member's future bookings.  Every member and court used here is created
with a random value inside the test.
"""

import os
import sys
import uuid
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import system_helpers as H  # noqa: E402
from system_helpers import DENIED, SUCCESS, Browser  # noqa: E402


def test_system_uc02_admin_creates_member_with_initial_password(admin):
    """Verifies: UC-02, SC-03, REQ-023-AC1, REQ-004-AC1"""
    email, password = H.create_member(admin, "Created Member")

    browser, answer = H.login(email, password)
    assert answer.status in SUCCESS, (
        "a member created by an admin must log in with the e-mail address and "
        "the initial password, got %s: %s" % (answer.status, (answer.text or "")[:300])
    )
    assert browser.has_session_cookie(), "that login must create a session"


def test_system_uc02_member_list_shows_name_email_and_fee_status(admin):
    """Verifies: UC-02, REQ-003-AC1, REQ-003-AC2"""
    email, password = H.create_member(admin, "Listed Member")

    page = admin.get("/members")
    assert page.status == 200, (
        "the admin must get the member list, got %s: %s"
        % (page.status, (page.text or "")[:300])
    )
    text = page.text
    assert email in text, "the member list must show the member's e-mail address"
    assert "Listed Member" in text, "the member list must show the member's name"
    assert "fee" in text.lower(), "the member list must show the fee status"
    assert password not in text, (
        "the member list must not show the member's password"
    )


def test_system_uc02_admin_edits_member_and_change_is_stored(admin):
    """Verifies: UC-02, REQ-004-AC1, REQ-003-AC1"""
    email, password = H.create_member(admin, "Before Edit")
    ident = H.member_id(admin, email)
    assert ident, "the member list must identify the created member"

    new_name = H.unique("After Edit")
    answer = H.post(
        admin,
        "/members/%s" % ident,
        {"name": new_name, "email": email, "adminFlag": False},
    )
    assert answer.status in SUCCESS, (
        "editing a member as admin should succeed, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )

    page = admin.get("/members")
    assert new_name in page.text, "the edited member data must be stored and shown"
    assert "Before Edit" not in page.text


def test_system_uc02_admin_flag_grants_rights_at_next_login(admin):
    """Verifies: UC-02, REQ-004-AC2, REQ-002-AC2"""
    email, password = H.create_member(admin, "Promoted Member")

    before, before_answer = H.login(email, password)
    assert before_answer.status in SUCCESS
    assert before.get("/members").status in DENIED, (
        "before the flag is set the member must not manage members"
    )

    ident = H.member_id(admin, email)
    assert ident, "the member list must identify the created member"
    flag = H.post(admin, "/members/%s/admin" % ident, {"adminFlag": True})
    assert flag.status in SUCCESS, (
        "setting the admin flag as admin should succeed, got %s: %s"
        % (flag.status, (flag.text or "")[:300])
    )

    after, after_answer = H.login(email, password)
    assert after_answer.status in SUCCESS
    assert after.get("/members").status == 200, (
        "after the flag change and a new login the member must have admin rights"
    )


def test_system_uc02_duplicate_email_rejected(admin):
    """Verifies: UC-02, REQ-004-AC1, REQ-023-AC1"""
    email, password = H.create_member(admin, "First Owner")

    answer = H.post(
        admin,
        "/members",
        {
            "name": "Second Owner",
            "email": email,
            "initialPassword": H.unique("pw"),
            "adminFlag": False,
        },
    )
    assert answer.status == 409, (
        "creating a second member with the same e-mail address must be "
        "rejected with 409, got %s: %s" % (answer.status, (answer.text or "")[:300])
    )

    # the first account is untouched
    browser, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS
    assert browser.has_session_cookie()


def test_system_uc02_incomplete_member_rejected(admin):
    """Verifies: UC-02, REQ-023-AC1"""
    answer = H.post(
        admin,
        "/members",
        {
            "name": "",
            "email": "sys.incomplete.%s@club.test" % uuid.uuid4().hex[:10],
            "initialPassword": "",
            "adminFlag": False,
        },
    )
    assert answer.status == 400, (
        "creating a member without name and initial password must be rejected "
        "with 400, got %s: %s" % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc02_normal_member_cannot_create_member(admin):
    """Verifies: UC-02, REQ-002-AC1"""
    email, password = H.create_member(admin, "Sneaky Member")
    browser, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS

    answer = H.post(
        browser,
        "/members",
        {
            "name": "Illegal Account",
            "email": "sys.illegal.%s@club.test" % uuid.uuid4().hex[:10],
            "initialPassword": H.unique("pw"),
            "adminFlag": True,
        },
    )
    assert answer.status in DENIED, (
        "a normal member must not create member accounts, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc02_edit_unknown_member_not_found(admin):
    """Verifies: UC-02, REQ-004-AC1"""
    email, password = H.create_member(admin, "Editable Member")
    ident = H.member_id(admin, email)
    assert ident, "the member list must identify the created member"

    page = admin.get("/members/%s/edit" % ident)
    assert page.status == 200, (
        "the admin must get the edit form of a member that exists, got %s: %s"
        % (page.status, (page.text or "")[:300])
    )

    ghost_email = "sys.ghost.%s@club.test" % uuid.uuid4().hex[:10]
    answer = H.post(
        admin,
        "/members/%s" % uuid.uuid4(),
        {"name": "Ghost Member", "email": ghost_email, "adminFlag": False},
    )
    assert answer.status == 404, (
        "saving an edit for a member that doesn't exist must answer 404, got "
        "%s: %s" % (answer.status, (answer.text or "")[:300])
    )

    listed = admin.get("/members")
    assert ghost_email not in listed.text, (
        "a refused edit must not create a member, got %s"
        % (listed.text or "")[:300]
    )


def test_system_uc02_delete_member_cancels_future_bookings(admin):
    """Verifies: UC-02, SC-02, REQ-027-AC1, REQ-027-AC2"""
    court = H.create_court(admin, "tennis")
    email, password = H.create_member(admin, "Leaving Member")
    browser, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS

    start = H.future_slot(3, 9)
    booked = H.book(browser, court, start)
    assert booked.status in SUCCESS, (
        "the member should be able to book the free slot, got %s: %s"
        % (booked.status, (booked.text or "")[:300])
    )

    ident = H.member_id(admin, email)
    assert ident, "the member list must identify the created member"
    deleted = H.post(admin, "/members/%s/delete" % ident, {})
    assert deleted.status in SUCCESS, (
        "deleting the member as admin should succeed, got %s: %s"
        % (deleted.status, (deleted.text or "")[:300])
    )

    page = admin.get("/members")
    assert email not in page.text, "a deleted member must no longer be listed"

    # the deleted member's future booking is cancelled: the court slot is free
    other_email, other_password = H.create_member(admin, "Next Member")
    other, other_login = H.login(other_email, other_password)
    assert other_login.status in SUCCESS
    again = H.book(other, court, start)
    assert again.status in SUCCESS, (
        "after deleting the member the court slot must be bookable again, got "
        "%s: %s" % (again.status, (again.text or "")[:300])
    )


def test_system_uc02_member_created_now_is_listed_with_current_year_fee(admin):
    """Verifies: UC-02, SC-03, REQ-003-AC1, REQ-017-AC2"""
    email, password = H.create_member(admin, "Fee Member")
    ident = H.member_id(admin, email)
    assert ident, "the member list must identify the created member"

    page = admin.get("/fees/%s/%d" % (ident, date.today().year))
    assert page.status == 200, (
        "a member created by an admin must have a fee record for the current "
        "year, got %s: %s" % (page.status, (page.text or "")[:300])
    )
    assert "open" in page.text.lower(), (
        "a fee that has not been marked paid must be shown as open"
    )


def test_system_uc02_visitor_cannot_open_the_member_admin_page():
    """Verifies: UC-02, REQ-002-AC1"""
    answer = H.Browser().get("/members/new")
    assert answer.status == 401, (
        "a visitor without a login session must not reach the member-admin "
        "page (/members/new) and must be told to log in (401), got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc02_normal_member_cannot_open_the_member_admin_page(admin):
    """Verifies: UC-02, REQ-002-AC1"""
    email, password = H.create_member(admin, "Admin Page Intruder")
    member, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS, (
        "the member should log in, got %s: %s"
        % (login_answer.status, (login_answer.text or "")[:300])
    )

    answer = member.get("/members")
    assert answer.status == 403, (
        "a logged-in member without the admin flag must not reach the "
        "member-admin page (403), got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc02_admin_opens_the_member_admin_page(admin):
    """Verifies: UC-02, REQ-002-AC2"""
    answer = admin.get("/members/new")
    assert answer.status == 200, (
        "a logged-in admin must get the create-member page, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
    assert "member" in (answer.text or "").lower(), (
        "the create-member page must be about members, got %s"
        % (answer.text or "")[:300]
    )
