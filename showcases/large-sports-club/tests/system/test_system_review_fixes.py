"""System tests for the fixes after the code review of PR #24 (made by hand).

A member reads the own open bookings from GET /api/bookings/mine, the public team
list shows no players, and a club match is not bound by the members' booking window.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import system_helpers as H  # noqa: E402
from system_helpers import SUCCESS  # noqa: E402


def _member(admin, name):
    email, password = H.create_member(admin, name)
    browser, answer = H.login(email, password)
    assert answer.status in SUCCESS, (answer.status, answer.text)
    return email, browser


def test_system_uc07_own_bookings_endpoint_returns_only_the_members_bookings(admin):
    """Verifies: UC-07, SC-19, REQ-028-AC1, REQ-028-AC3"""
    court_name = H.unique("Court mine")
    court = H.create_court(admin, "tennis", court_name)
    _, owner = _member(admin, "Owner of a booking")
    _, other = _member(admin, "Other member")
    booked = H.book(owner, court, H.future_slot(4, 11))
    assert booked.status in SUCCESS, (booked.status, booked.text)

    mine = H.get(owner, "/api/bookings/mine")
    assert mine.status == 200, (mine.status, mine.text)
    (entry,) = [e for e in H.json_body(mine) if e.get("courtName") == court_name]
    assert entry["start"].startswith(H.future_slot(4, 11)) and entry["end"] and entry["bookingId"]

    theirs = H.get(other, "/api/bookings/mine")
    assert theirs.status == 200 and all(
        e.get("courtName") != court_name for e in H.json_body(theirs)
    ), theirs.text

    visitor = H.Browser()
    assert H.get(visitor, "/api/bookings/mine").status in (401, 403)


def test_system_uc04_public_team_list_shows_no_players(admin):
    """Verifies: UC-04, REQ-002-AC1, REQ-005-AC1"""
    email, _ = _member(admin, "Private Player")
    player = H.member_id(admin, email)
    team_name = H.unique("Team private")
    H.create_team(admin, team_name, "tennis", [player])

    (public,) = [t for t in H.json_body(H.get(H.Browser(), "/api/teams")) if t["name"] == team_name]
    assert "playerIds" not in public and "playerNames" not in public, public
    (full,) = [t for t in H.json_body(H.get(admin, "/api/teams")) if t["name"] == team_name]
    assert full["playerIds"] == [player] and full["playerNames"] == ["Private Player"]


def test_system_uc09_a_club_match_is_not_bound_by_the_members_booking_window(admin):
    """Verifies: UC-09, SC-20, REQ-010-AC3, REQ-011-AC1"""
    court = H.create_court(admin, "tennis")
    home = H.create_team(admin, H.unique("Home far"), "tennis")
    away = H.create_team(admin, H.unique("Away far"), "tennis")
    # 20 days ahead at 07:00: outside both of the members' rules (REQ-007)
    H.schedule_match(admin, home, away, court, "tennis", days=20, hour=7)
