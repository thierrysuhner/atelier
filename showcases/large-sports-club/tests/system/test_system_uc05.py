"""System tests for UC-05 "Manage courts" (REQ-006).

An admin saves courts through the court form over HTTP; each court belongs to
exactly one sport, tennis or badminton.  Court names are random, so the court a
test creates is never confused with one another test created.
"""

import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import system_helpers as H  # noqa: E402
from system_helpers import DENIED, SUCCESS, Browser  # noqa: E402


def test_system_uc05_admin_creates_court_with_sport(admin):
    """Verifies: UC-05, SC-06, REQ-006-AC1"""
    name = "Tennis Court " + uuid.uuid4().hex[:8]

    answer = H.post(admin, "/courts", {"name": name, "sport": "tennis"})
    assert answer.status in SUCCESS, (
        "creating a court with a sport as admin should succeed, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )

    # the stored court can be used for a booking: that is the observable
    # proof that the court with its sport was stored under the id just read
    ident = H.extract_id(answer, "courtId", "id")
    assert ident, (
        "the saved court must be identifiable in the answer, got %s"
        % ((answer.text or "")[:300],)
    )

    email, password = H.create_member(admin, "Court Prober")
    member, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS, (
        "the member should log in, got %s: %s"
        % (login_answer.status, (login_answer.text or "")[:300])
    )
    booked = H.book(member, ident, H.future_slot(6, 18))
    assert booked.status in SUCCESS, (
        "the court just created must be stored and bookable, got %s: %s"
        % (booked.status, (booked.text or "")[:300])
    )


def test_system_uc05_admin_creates_badminton_court(admin):
    """Verifies: UC-05, REQ-006-AC1"""
    name = "Badminton Court " + uuid.uuid4().hex[:8]

    answer = H.post(admin, "/courts", {"name": name, "sport": "badminton"})
    assert answer.status in SUCCESS, (
        "creating a badminton court as admin should succeed, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc05_sport_outside_the_two_allowed_rejected(admin):
    """Verifies: UC-05, REQ-006-AC1"""
    answer = H.post(
        admin, "/courts", {"name": "Squash Court " + uuid.uuid4().hex[:8], "sport": "squash"}
    )
    assert answer.status == 400, (
        "a court with a sport other than tennis or badminton must be rejected "
        "with 400, got %s: %s" % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc05_empty_court_name_rejected(admin):
    """Verifies: UC-05, REQ-006-AC1"""
    answer = H.post(admin, "/courts", {"name": "", "sport": "tennis"})
    assert answer.status == 400, (
        "a court without a name must be rejected with 400, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc05_normal_member_cannot_create_court(admin):
    """Verifies: UC-05, REQ-002-AC1"""
    email, password = H.create_member(admin, "Court Intruder")
    browser, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS

    answer = H.post(
        browser, "/courts", {"name": "Illegal Court " + uuid.uuid4().hex[:8], "sport": "tennis"}
    )
    assert answer.status in DENIED, (
        "a normal member must not create courts, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc05_visitor_cannot_open_court_form():
    """Verifies: UC-05, REQ-002-AC1"""
    answer = Browser().get("/courts/new")
    assert answer.status == 401, (
        "a visitor without a login session must not reach the court form and "
        "must be told to log in (401), got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc05_normal_member_cannot_open_court_form(admin):
    """Verifies: UC-05, REQ-002-AC1"""
    email, password = H.create_member(admin, "Court Form Intruder")
    member, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS, (
        "the member should log in, got %s: %s"
        % (login_answer.status, (login_answer.text or "")[:300])
    )

    answer = member.get("/courts/new")
    assert answer.status == 403, (
        "a logged-in member without the admin flag must not reach the court "
        "form (403), got %s: %s" % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc05_admin_opens_court_form(admin):
    """Verifies: UC-05, REQ-002-AC2"""
    answer = admin.get("/courts/new")
    assert answer.status == 200, (
        "a logged-in admin must get the court form, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
