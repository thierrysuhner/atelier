"""System tests for UC-09 "Schedule a club match" (REQ-011).

An admin schedules a club match through the web front end with date and time,
sport, home team, away team and court.  The teams and the court a test uses are
created by the test itself, with random names.
"""

import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import system_helpers as H  # noqa: E402
from system_helpers import DENIED, SUCCESS  # noqa: E402


def _teams_and_court(admin, sport="tennis"):
    court = H.create_court(admin, sport)
    home = H.create_team(admin, H.unique("Home " + sport), sport)
    away = H.create_team(admin, H.unique("Away " + sport), sport)
    return home, away, court


def test_system_uc09_admin_schedules_club_match(admin):
    """Verifies: UC-09, SC-10, REQ-011-AC1"""
    home, away, court = _teams_and_court(admin)

    answer = H.post(
        admin,
        "/matches",
        {
            "dateTime": H.future_slot(7, 10),
            "sport": "tennis",
            "homeTeamId": home,
            "awayTeamId": away,
            "courtId": court,
        },
    )
    assert answer.status in SUCCESS, (
        "scheduling a match with date and time, sport, home team, away team "
        "and court must be stored, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
    assert H.extract_id(answer, "matchId", "id"), (
        "the scheduled match must be identifiable in a later answer"
    )


def test_system_uc09_admin_schedules_match_and_lists_it_with_names(admin):
    """Verifies: UC-09, SC-20, REQ-011-AC1, REQ-010-AC3"""
    court_name = "SC20 Court %s" % uuid.uuid4().hex[:8]
    court = H.create_court(admin, "tennis", name=court_name)
    home_name = H.unique("SC20 Home")
    away_name = H.unique("SC20 Away")
    home = H.create_team(admin, home_name, "tennis")
    away = H.create_team(admin, away_name, "tennis")
    when = H.future_slot(9, 11)

    match = H.schedule_match(admin, home, away, court, "tennis", days=9, hour=11)
    assert match, "the scheduled match must be identifiable"

    # the scheduled match's 60-minute court slot is reserved: a member cannot
    # take it afterwards
    email, password = H.create_member(admin, "SC20 Reservation Member")
    member, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS
    taken = H.book(member, court, when)
    assert taken.status == 409, (
        "scheduling a match must reserve its court slot, a member booking it "
        "must be rejected with 409, got %s: %s"
        % (taken.status, (taken.text or "")[:300])
    )

    # the match list shows the court and team names rather than their ids
    listing = admin.get("/api/matches")
    assert listing.status == 200, (
        "the scheduled match must be listed, got %s: %s"
        % (listing.status, (listing.text or "")[:300])
    )
    entry = H.find_entry(H.json_body(listing), match)
    assert entry is not None, (
        "the scheduled match must be in the match list, got %s"
        % (listing.text or "")[:600]
    )
    shown = repr(entry)
    assert home_name in shown, (
        "the match list must show the home team by name %r, got %r"
        % (home_name, entry)
    )
    assert away_name in shown, (
        "the match list must show the away team by name %r, got %r"
        % (away_name, entry)
    )
    assert court_name in shown, (
        "the match list must show the court by name %r, got %r"
        % (court_name, entry)
    )


def test_system_uc09_scheduling_a_match_reserves_its_court_slot(admin):
    """Verifies: UC-09, REQ-010-AC3"""
    home, away, court = _teams_and_court(admin)
    when = H.future_slot(8, 10)

    match = H.schedule_match(
        admin, home, away, court, "tennis", days=8, hour=10
    )
    assert match, "the scheduled match must be identifiable"

    # the court slot is now booked for the match: a member cannot take it
    email, password = H.create_member(admin, "Reservation Member")
    member, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS
    taken = H.book(member, court, when)
    assert taken.status == 409, (
        "scheduling a match must reserve its court slot, a member booking it "
        "must be rejected with 409, got %s: %s"
        % (taken.status, (taken.text or "")[:300])
    )


def test_system_uc09_match_refused_when_its_court_slot_is_taken(admin):
    """Verifies: UC-09, REQ-010-AC3, REQ-010-AC2"""
    home, away, court = _teams_and_court(admin)
    H.schedule_match(admin, home, away, court, "tennis", days=8, hour=12)

    home2, away2, _ = _teams_and_court(admin)
    answer = H.post(
        admin,
        "/matches",
        {
            "dateTime": H.future_slot(8, 12),
            "sport": "tennis",
            "homeTeamId": home2,
            "awayTeamId": away2,
            "courtId": court,
        },
    )
    assert answer.status >= 400, (
        "a match whose court slot is already booked for that court must be "
        "refused, got %s: %s" % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc09_match_without_court_rejected(admin):
    """Verifies: UC-09, REQ-011-AC2"""
    home, away, court = _teams_and_court(admin)

    answer = H.post(
        admin,
        "/matches",
        {
            "dateTime": H.future_slot(7, 11),
            "sport": "tennis",
            "homeTeamId": home,
            "awayTeamId": away,
            "courtId": "",
        },
    )
    assert answer.status >= 400, (
        "a match with a missing required field must be rejected, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc09_match_with_unknown_team_not_found(admin):
    """Verifies: UC-09, REQ-011-AC2"""
    home, away, court = _teams_and_court(admin)

    answer = H.post(
        admin,
        "/matches",
        {
            "dateTime": H.future_slot(7, 12),
            "sport": "tennis",
            "homeTeamId": home,
            "awayTeamId": "00000000-0000-0000-0000-000000000000",
            "courtId": court,
        },
    )
    assert answer.status == 404, (
        "a match with a team that doesn't exist must be rejected with 404, got "
        "%s: %s" % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc09_match_with_same_home_and_away_team_rejected(admin):
    """Verifies: UC-09, REQ-011-AC2"""
    home, away, court = _teams_and_court(admin)

    answer = H.post(
        admin,
        "/matches",
        {
            "dateTime": H.future_slot(7, 13),
            "sport": "tennis",
            "homeTeamId": home,
            "awayTeamId": home,
            "courtId": court,
        },
    )
    assert answer.status == 400, (
        "a match whose home and away team are the same must be rejected with "
        "400, got %s: %s" % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc09_normal_member_cannot_schedule_match(admin):
    """Verifies: UC-09, REQ-002-AC1"""
    home, away, court = _teams_and_court(admin)
    email, password = H.create_member(admin, "Match Intruder")
    member, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS

    answer = H.post(
        member,
        "/matches",
        {
            "dateTime": H.future_slot(7, 14),
            "sport": "tennis",
            "homeTeamId": home,
            "awayTeamId": away,
            "courtId": court,
        },
    )
    assert answer.status in DENIED, (
        "a normal member must not schedule club matches, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc09_visitor_cannot_open_match_form():
    """Verifies: UC-09, REQ-002-AC1"""
    answer = H.Browser().get("/matches/new")
    assert answer.status == 401, (
        "a visitor without a login session must not reach the match form and "
        "must be told to log in (401), got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc09_normal_member_cannot_open_match_form(admin):
    """Verifies: UC-09, REQ-002-AC1"""
    email, password = H.create_member(admin, "Match Form Intruder")
    member, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS, (
        "the member should log in, got %s: %s"
        % (login_answer.status, (login_answer.text or "")[:300])
    )

    answer = member.get("/matches/new")
    assert answer.status == 403, (
        "a logged-in member without the admin flag must not reach the match "
        "form (403), got %s: %s" % (answer.status, (answer.text or "")[:300])
    )


def test_system_uc09_admin_opens_match_form(admin):
    """Verifies: UC-09, REQ-002-AC2"""
    answer = admin.get("/matches/new")
    assert answer.status == 200, (
        "a logged-in admin must get the match form, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
