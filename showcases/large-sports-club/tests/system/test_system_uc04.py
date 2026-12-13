"""System tests for UC-04 "Manage teams and assign players" (REQ-005).

Teams are saved through the admin team form over HTTP.  A member may belong to
at most one team per sport, which is checked by trying the assignments in the
running system: every member and team name used here is created by the test.
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import system_helpers as H  # noqa: E402
from system_helpers import DENIED, SUCCESS, Browser  # noqa: E402


def test_system_uc04_admin_creates_team_with_sport_and_players(admin):
    """Verifies: UC-04, SC-05, REQ-005-AC1"""
    email, _ = H.create_member(admin, "Team Player")
    player = H.member_id(admin, email)
    assert player, "the member list must identify the created player"

    team_id = H.create_team(admin, H.unique("Tennis A"), "tennis", [player])
    assert team_id, "the saved team must be identifiable in a later answer"


def test_system_uc04_team_form_offers_players_by_member_name(admin):
    """Verifies: UC-04, SC-05, REQ-005-AC1"""
    name = H.unique("Pickable Player")
    email, _ = H.create_member(admin, name)
    player = H.member_id(admin, email)
    assert player, "the member list must identify the created player"

    # the team form is part of the one web front end; its player picker is
    # filled with the members the admin may pick (SC-05: listMembers), so the
    # form must offer a player picker and the member list it is filled from
    # must name the member
    app = admin.get("/")
    assert app.status == 200, (
        "the admin must reach the web front end, got %s: %s"
        % (app.status, (app.text or "")[:300])
    )
    picker = re.compile(
        r"<(?:select|datalist|input)\b[^>]*(?:id|name)\s*=\s*[\"']?"
        r"(?:teamPlayerIds|playerIds)[\"'\s>]",
        re.I,
    )
    assert picker.search(app.text or ""), (
        "the team form must offer a player picker (a select or input named "
        "playerIds/teamPlayerIds), got %s" % (app.text or "")[:600]
    )

    members = admin.get("/members")
    assert members.status == 200, (
        "the member list that fills the player picker must answer, got %s: %s"
        % (members.status, (members.text or "")[:300])
    )
    assert name in (members.text or ""), (
        "the player picker must offer the member by name %r, the member list "
        "it is filled from does not show it: %s"
        % (name, (members.text or "")[:800])
    )

    H.create_team(admin, H.unique("Named Player Team"), "tennis", [player])

    teams = admin.get("/api/teams")
    assert teams.status == 200, (
        "the team list must answer, got %s: %s"
        % (teams.status, (teams.text or "")[:300])
    )
    assert name in (teams.text or ""), (
        "the team list must show the player by name %r, got %s"
        % (name, (teams.text or "")[:800])
    )


def test_system_uc04_second_tennis_team_assignment_rejected(admin):
    """Verifies: UC-04, REQ-005-AC2"""
    email, _ = H.create_member(admin, "One Sport Player")
    player = H.member_id(admin, email)
    assert player, "the member list must identify the created player"

    H.create_team(admin, H.unique("Tennis One"), "tennis", [player])

    answer = H.post(
        admin,
        "/teams",
        {"name": H.unique("Tennis Two"), "sport": "tennis", "playerIds": [player]},
    )
    assert answer.status >= 400, (
        "assigning a member who already plays tennis to a second tennis team "
        "must be rejected, got %s: %s" % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc04_badminton_team_assignment_accepted(admin):
    """Verifies: UC-04, REQ-005-AC3"""
    email, _ = H.create_member(admin, "Two Sports Player")
    player = H.member_id(admin, email)
    assert player, "the member list must identify the created player"

    H.create_team(admin, H.unique("Tennis Club"), "tennis", [player])
    H.create_team(admin, H.unique("Badminton Club"), "badminton", [player])


def test_system_uc04_unknown_player_rejected(admin):
    """Verifies: UC-04, REQ-005-AC1"""
    answer = H.post(
        admin,
        "/teams",
        {
            "name": H.unique("Ghost Team"),
            "sport": "tennis",
            "playerIds": ["00000000-0000-0000-0000-000000000000"],
        },
    )
    assert answer.status == 400, (
        "assigning a player that doesn't exist must be rejected with 400, got "
        "%s: %s" % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc04_team_without_sport_rejected(admin):
    """Verifies: UC-04, REQ-005-AC1"""
    answer = H.post(admin, "/teams", {"name": H.unique("No Sport"), "sport": "", "playerIds": []})
    assert answer.status == 400, (
        "saving a team without a sport must be rejected with 400, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc04_normal_member_cannot_save_team(admin):
    """Verifies: UC-04, REQ-002-AC1"""
    email, password = H.create_member(admin, "Team Intruder")
    browser, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS

    answer = H.post(
        browser,
        "/teams",
        {"name": H.unique("Illegal Team"), "sport": "tennis", "playerIds": []},
    )
    assert answer.status in DENIED, (
        "a normal member must not save teams, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc04_visitor_cannot_open_team_form():
    """Verifies: UC-04, REQ-002-AC1"""
    answer = Browser().get("/teams/new")
    assert answer.status == 401, (
        "a visitor without a login session must not reach the team form and "
        "must be told to log in (401), got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc04_normal_member_cannot_open_team_form(admin):
    """Verifies: UC-04, REQ-002-AC1"""
    email, password = H.create_member(admin, "Team Form Intruder")
    member, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS, (
        "the member should log in, got %s: %s"
        % (login_answer.status, (login_answer.text or "")[:300])
    )

    answer = member.get("/teams/new")
    assert answer.status == 403, (
        "a logged-in member without the admin flag must not reach the team "
        "form (403), got %s: %s" % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc04_admin_opens_team_form(admin):
    """Verifies: UC-04, REQ-002-AC2"""
    answer = admin.get("/teams/new")
    assert answer.status == 200, (
        "a logged-in admin must get the team form, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
