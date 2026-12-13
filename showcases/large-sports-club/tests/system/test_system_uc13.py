"""System tests for UC-13 "Write and read overdue-fee reminders" (REQ-018, REQ-026).

The daily job runs on its own; the only thing a user of the running system can
do is read the reminder list of the board through the web front end, so that is
what these tests check: the list is reachable for the board only, and every
entry it shows carries member name, amount and days overdue.
"""

import json
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import system_helpers as H  # noqa: E402
from system_helpers import DENIED, SUCCESS  # noqa: E402


def test_system_uc13_visitor_cannot_read_the_reminders():
    """Verifies: UC-13, SC-16, REQ-018-AC2"""
    answer = H.Browser().get("/reminders")
    assert answer.status in DENIED, (
        "a visitor must not read the board's reminder list, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc13_normal_member_cannot_read_the_reminders(admin):
    """Verifies: UC-13, SC-16, REQ-018-AC2"""
    email, password = H.create_member(admin, "Reminder Intruder")
    member, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS

    answer = member.get("/reminders")
    assert answer.status == 403, (
        "a normal member must not read the board's reminder list; 403 "
        "expected, got %s: %s" % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc13_board_reads_the_reminder_list(admin):
    """Verifies: UC-13, SC-16, REQ-018-AC2, REQ-026-AC1"""
    # a member whose fee is still open after the due date exists after the
    # daily job has run; give the job members to work with
    email, password = H.create_member(admin, "Overdue Member")
    ident = H.member_id(admin, email)
    assert ident, "the member list must identify the created member"

    # an open fee record for the current year, never marked paid
    fee = admin.get("/fees/%s/%d" % (ident, date.today().year))
    assert fee.status == 200, (
        "every member must have a fee record for the current year, got %s: %s"
        % (fee.status, (fee.text or "")[:300])
    )

    answer = admin.get("/reminders")
    assert answer.status == 200, (
        "the board must get the reminder list, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )

    # The daily job runs on its own and this deployment keeps its data, so the
    # list may still be empty when the test runs.  Every entry that is there
    # must carry the member name, the fee amount and the days overdue.
    body = H.json_body(answer)
    assert body is not None, (
        "the board's reminder list must answer with the reminders, got %s"
        % ((answer.text or "")[:300],)
    )
    entries = []
    if isinstance(body, list):
        entries = body
    elif isinstance(body, dict):
        for key in ("reminders", "entries", "items"):
            if isinstance(body.get(key), list):
                entries = body[key]
                break
    for entry in entries:
        entry_text = json.dumps(entry).lower()
        assert "amount" in entry_text, (
            "a reminder entry must show the fee amount, got %s" % entry_text[:300]
        )
        assert "day" in entry_text, (
            "a reminder entry must show the number of days overdue, got %s"
            % entry_text[:300]
        )
        assert "member" in entry_text or "name" in entry_text, (
            "a reminder entry must show the member's name, got %s" % entry_text[:300]
        )
