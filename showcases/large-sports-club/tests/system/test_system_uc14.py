"""System tests for UC-14 "Daily backup and restore" (REQ-019, REQ-020).

The daily backup runs on its own; through the web front end the board can
restore the stored data from a daily backup.  The tests open that page as a
visitor, as a normal member and as the board, and check the answers documented
for the restore route.
"""

import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import system_helpers as H  # noqa: E402
from system_helpers import DENIED, SUCCESS  # noqa: E402


def test_system_uc14_visitor_cannot_open_the_backup_page():
    """Verifies: UC-14, SC-17, REQ-020-AC2"""
    answer = H.Browser().get("/backup")
    assert answer.status == 401, (
        "a visitor without a login session must not reach the backup page "
        "and must be told to log in (401), got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc14_normal_member_cannot_open_the_backup_page(admin):
    """Verifies: UC-14, REQ-002-AC1"""
    email, password = H.create_member(admin, "Backup Page Intruder")
    member, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS, (
        "the member should log in, got %s: %s"
        % (login_answer.status, (login_answer.text or "")[:300])
    )

    answer = member.get("/backup")
    assert answer.status == 403, (
        "a logged-in member without the admin flag must not reach the backup "
        "page (403), got %s: %s" % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc14_board_opens_the_backup_page(admin):
    """Verifies: UC-14, SC-17, REQ-020-AC2"""
    answer = admin.get("/backup")
    assert answer.status == 200, (
        "the board must get the restore page, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
    # the deployment answers the page routes with a page descriptor (the page's
    # name), so the answer identifies the page the board reached
    text = answer.text.lower()
    assert "backup" in text, (
        "the board must reach the backup page, got %s" % (answer.text or "")[:300]
    )


def test_system_uc14_normal_member_cannot_restore_the_data(admin):
    """Verifies: UC-14, REQ-020-AC2"""
    email, password = H.create_member(admin, "Restore Intruder")
    member, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS

    answer = H.post(member, "/backup/restore", {"backupPath": "any.dump"})
    assert answer.status in DENIED, (
        "a normal member must not restore the stored data, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc14_restore_without_a_path_rejected(admin):
    """Verifies: UC-14, SC-17, REQ-020-AC2"""
    answer = H.post(admin, "/backup/restore", {"backupPath": ""})
    assert answer.status == 400, (
        "restoring without a backup path must be rejected with 400, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc14_restore_of_unknown_backup_not_found(admin):
    """Verifies: UC-14, SC-17, REQ-020-AC2"""
    answer = H.post(
        admin, "/backup/restore", {"backupPath": "no-such-backup-%s.dump" % uuid.uuid4().hex[:8]}
    )
    assert answer.status == 404, (
        "restoring a backup that doesn't exist must answer 404, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc14_all_functions_reachable_through_one_web_front_end(admin):
    """Verifies: REQ-022-AC1, REQ-022-AC2"""
    page = admin.get("/")
    assert page.status == 200, (
        "the one web front end must serve its app page at /, got %s: %s"
        % (page.status, (page.text or "")[:300])
    )
    text = (page.text or "").lower()

    # member, booking and scoreboard functions are all reached from that page
    for fragment, what in (
        ("member", "member administration"),
        ("/bookings", "court booking"),
        ("/teams", "team administration"),
        ("/courts", "court administration"),
        ("/matches", "club matches"),
        ("scoreboard", "the live scoreboard"),
        ("/fees", "the yearly fee"),
        ("/backup", "the daily backup"),
    ):
        assert fragment in text, (
            "the app page must reach %s (fragment %r), got %s"
            % (what, fragment, (page.text or "")[:600])
        )

    # the member and scoreboard pages behind that one front end still serve
    for serving_page in ("/members", "/bookings/new", "/scoreboard", "/backup"):
        assert admin.get(serving_page).status == 200, (
            "the front end must serve %s" % serving_page
        )


def test_system_uc14_member_data_is_still_there_after_a_refused_restore(admin):
    """Verifies: UC-14, REQ-019-AC1"""
    email, password = H.create_member(admin, "Persistent Member")

    refused = H.post(admin, "/backup/restore", {"backupPath": "no-such-backup.dump"})
    assert refused.status == 404

    page = admin.get("/members")
    assert page.status == 200
    assert email in page.text, (
        "the stored member data must still be there after a refused restore"
    )
