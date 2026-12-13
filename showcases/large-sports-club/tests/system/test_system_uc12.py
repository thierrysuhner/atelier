"""System tests for UC-12 "Configure yearly fee and mark fees paid" (REQ-017).

The board (an admin) sets one club-wide fee amount per year through the web
front end, existing fee records take that amount, and admins mark a member's
fee for a year as paid.  Every test creates its own member, so fee records of
other tests cannot be confused with it.
"""

import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import system_helpers as H  # noqa: E402
from system_helpers import DENIED, SUCCESS  # noqa: E402

_AMOUNT = 175.5


def test_system_uc12_board_sets_the_yearly_fee_for_the_members(admin):
    """Verifies: UC-12, SC-14, REQ-017-AC1"""
    email, password = H.create_member(admin, "Fee Schedule Member")
    ident = H.member_id(admin, email)
    assert ident, "the member list must identify the created member"
    year = date.today().year

    answer = H.post(admin, "/fees/schedule", {"year": year, "amount": _AMOUNT})
    assert answer.status in SUCCESS, (
        "the board setting the club-wide fee for %d should succeed, got %s: %s"
        % (year, answer.status, (answer.text or "")[:300])
    )

    page = admin.get("/fees/%s/%d" % (ident, year))
    assert page.status == 200, (
        "the fee record of the member for %d must be shown, got %s: %s"
        % (year, page.status, (page.text or "")[:300])
    )
    assert "175.5" in page.text, (
        "the member's fee record must use the club-wide amount of 175.5, got %s"
        % (page.text or "")[:300]
    )


def test_system_uc12_admin_marks_a_fee_paid(admin):
    """Verifies: UC-12, SC-14, REQ-017-AC3"""
    email, password = H.create_member(admin, "Paying Member")
    ident = H.member_id(admin, email)
    assert ident, "the member list must identify the created member"
    year = date.today().year

    before = admin.get("/fees/%s/%d" % (ident, year))
    assert before.status == 200
    assert "open" in before.text.lower(), (
        "a fee that has not been marked paid must be open, got %s"
        % (before.text or "")[:300]
    )

    answer = H.post(admin, "/fees/%s/%d/paid" % (ident, year), {})
    assert answer.status in SUCCESS, (
        "an admin marking the fee as paid should succeed, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )

    after = admin.get("/fees/%s/%d" % (ident, year))
    assert after.status == 200
    assert "paid" in after.text.lower(), (
        "after being marked paid the fee status must be paid, got %s"
        % (after.text or "")[:300]
    )

    listed = admin.get("/members")
    assert email in listed.text
    assert "paid" in listed.text.lower(), (
        "the member list must show the paid fee status"
    )


def test_system_uc12_negative_amount_rejected(admin):
    """Verifies: UC-12, REQ-017-AC1"""
    answer = H.post(
        admin, "/fees/schedule", {"year": date.today().year, "amount": -10}
    )
    assert answer.status == 400, (
        "a negative club-wide fee amount must be rejected with 400, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc12_normal_member_cannot_set_the_fee(admin):
    """Verifies: UC-12, REQ-002-AC1"""
    email, password = H.create_member(admin, "Fee Intruder")
    member, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS

    answer = H.post(member, "/fees/schedule", {"year": date.today().year, "amount": 1})
    assert answer.status in DENIED, (
        "a normal member must not set the club-wide fee, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc12_fee_record_of_unknown_member_not_found(admin):
    """Verifies: UC-12, REQ-017-AC1"""
    answer = admin.get("/fees/00000000-0000-0000-0000-000000000000/%d" % date.today().year)
    assert answer.status == 404, (
        "the fee record of a member that doesn't exist must answer 404, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc12_visitor_cannot_open_the_fee_page():
    """Verifies: UC-12, REQ-002-AC1"""
    answer = H.Browser().get("/fees/schedule")
    assert answer.status == 401, (
        "a visitor without a login session must not reach the fee "
        "configuration and must be told to log in (401), got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc12_normal_member_cannot_open_the_fee_page(admin):
    """Verifies: UC-12, REQ-002-AC1"""
    email, password = H.create_member(admin, "Fee Page Intruder")
    member, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS, (
        "the member should log in, got %s: %s"
        % (login_answer.status, (login_answer.text or "")[:300])
    )

    answer = member.get("/fees/schedule")
    assert answer.status == 403, (
        "a logged-in member without the admin flag must not reach the fee "
        "configuration (403), got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc12_admin_opens_the_fee_page(admin):
    """Verifies: UC-12, REQ-002-AC2"""
    answer = admin.get("/fees/schedule")
    assert answer.status == 200, (
        "a logged-in admin must get the fee configuration page, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
