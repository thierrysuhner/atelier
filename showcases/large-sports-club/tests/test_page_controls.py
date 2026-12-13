"""The app page of the one web front end (REQ-022).

Everything the club does is reached through one web front end, so the front
end must serve its app page at / and that page must carry the controls for the
functions that already have routes: club matches (create, start, enter a point,
undo, correct a result), marking a fee paid, listing backups and restoring one,
and a court picker for booking.  These tests drive the app itself, in-process.
"""

import os
import uuid

from fastapi.testclient import TestClient

import auth_service
import main
from team_court_controller import TeamCourtController


SUCCESS = (200, 201, 204, 302, 303, 307, 308)

COOKIE_NAMES = (
    "session",
    "session_token",
    "sessionToken",
    "sessionId",
    "sid",
    "token",
    "auth",
)


def _client():
    return TestClient(main.app)


# -- helpers for the scenario test of SC-18 ----------------------------------

def _env(name):
    for key in (name, "SYSTEM_" + name, "SEED_" + name, "INITIAL_" + name):
        value = os.environ.get(key)
        if value:
            return value
    return None


def _session_token(session, member_id, name):
    if not isinstance(session, dict):
        return session if isinstance(session, str) else None
    for key in ("token", "sessionToken", "sessionId", "id"):
        value = session.get(key)
        if isinstance(value, str) and value:
            return value
    for value in session.values():
        if isinstance(value, str) and value not in (member_id, name):
            return value
    return None


def _as_admin_session(client):
    """Present an admin session on `client`, exactly as an admin login does."""
    member_id = "page-admin-%s" % uuid.uuid4().hex[:10]
    name = "Page Admin"
    session = auth_service.create_session(member_id, True, name)
    token = _session_token(session, member_id, name)
    assert token, "the session helper must return a token for an admin session"
    for cookie_name in COOKIE_NAMES:
        client.cookies.set(cookie_name, token)
    return client


def _admin_client():
    """A test client that may manage courts and teams."""
    email, password = _env("ADMIN_EMAIL"), _env("ADMIN_PASSWORD")
    candidates = []
    if email and password:
        candidates.append((email, password))
    candidates.extend(
        [
            ("admin@example.com", "change-me-please"),
            ("admin@example.com", "admin"),
            ("admin@club.test", "admin123"),
        ]
    )
    for candidate_email, candidate_password in candidates:
        candidate = TestClient(main.app)
        answer = candidate.post(
            "/login",
            json={"email": candidate_email, "password": candidate_password},
        )
        if answer.status_code in SUCCESS and candidate.get("/members").status_code == 200:
            return candidate
    return _as_admin_session(TestClient(main.app))


def _entries(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("courts", "teams", "items", "data", "results"):
            if isinstance(payload.get(key), list):
                return payload[key]
        for value in payload.values():
            if isinstance(value, list):
                return value
    return []


def _mentions(entries, needle):
    return any(needle in repr(entry) for entry in entries)


def _value(entry, *names):
    """A field of a listed entry, whether it is a dict or an object."""
    if isinstance(entry, dict):
        lowered = {str(key).lower(): value for key, value in entry.items()}
        for name in names:
            if name.lower() in lowered:
                return lowered[name.lower()]
        return None
    for name in names:
        value = getattr(entry, name, None)
        if value is not None:
            return value
    return None


def test_uc22_app_page_is_served_at_root():
    """Verifies: REQ-022-AC2"""
    answer = _client().get("/")

    assert answer.status_code == 200, (
        "the one web front end must serve its app page at /, got %s: %s"
        % (answer.status_code, (answer.text or "")[:300])
    )
    assert (answer.text or "").strip(), "the app page at / must not be empty"


def test_uc22_app_page_carries_the_club_match_controls():
    """Verifies: REQ-011-AC1, REQ-012-AC1, REQ-012-AC2, REQ-015-AC2, REQ-022-AC2"""
    answer = _client().get("/")
    assert answer.status_code == 200
    text = answer.text or ""

    for fragment, what in (
        ("/matches", "create a club match"),
        ("/start", "start a match as referee"),
        ("/points", "enter a point for a side"),
        ("/undo", "undo the last entry"),
        ("/result", "correct a finished result"),
    ):
        assert fragment in text, (
            "the app page must expose a control to %s (route fragment %r)"
            % (what, fragment)
        )

    # the match section also lists the scheduled club matches, which the page
    # fills from the read endpoint
    assert "/api/matches" in text, (
        "the app page's match section must list the scheduled matches from "
        "GET /api/matches, so a referee can pick one"
    )
    lowered = text.lower()
    assert "match" in lowered, (
        "the app page's match section must name the club matches it lists"
    )
    for word, what in (
        ("start", "start a match as referee"),
        ("point", "enter a point for a side"),
        ("undo", "undo the last entry"),
        ("correct", "correct a finished result"),
    ):
        assert word in lowered, (
            "the app page must label the control to %s (word %r)" % (what, word)
        )


def test_uc22_app_page_carries_the_fee_and_backup_controls():
    """Verifies: REQ-017-AC3, REQ-020-AC2, REQ-022-AC2"""
    answer = _client().get("/")
    assert answer.status_code == 200
    text = answer.text or ""

    assert "/paid" in text, (
        "the app page's fee area must offer a control that marks a member's "
        "fee as paid (route fragment '/paid')"
    )
    assert "/backup/restore" in text, (
        "the app page's backup area must offer a restore action (route "
        "fragment '/backup/restore')"
    )

    lowered = text.lower()
    assert "paid" in lowered, (
        "the app page's fee area must label the control that marks a fee as paid"
    )
    assert "restore" in lowered, (
        "the app page's backup area must label the restore action"
    )


def test_uc22_app_page_carries_a_court_picker():
    """Verifies: REQ-007-AC1, REQ-022-AC2"""
    answer = _client().get("/")
    assert answer.status_code == 200
    text = answer.text or ""

    assert "courtId" in text, (
        "the booking form of the app page must let the member pick a court "
        "(a courtId control)"
    )
    assert "/api/courts" in text, (
        "the booking form of the app page must load the courts it offers from "
        "GET /api/courts"
    )


# -- scenario SC-18 ----------------------------------------------------------

def test_uc05_page_loads_the_court_and_team_lists():
    """Verifies: SC-18, REQ-005-AC1, REQ-006-AC1, REQ-022-AC2"""
    admin = _admin_client()
    court_name = "SC18 Court %s" % uuid.uuid4().hex[:8]
    team_name = "SC18 Team %s" % uuid.uuid4().hex[:8]

    court_answer = admin.post(
        "/courts", json={"name": court_name, "sport": "tennis"}
    )
    assert court_answer.status_code in SUCCESS, (
        "an admin must be able to save a court the page can list, got %s: %s"
        % (court_answer.status_code, (court_answer.text or "")[:300])
    )
    team_answer = admin.post(
        "/teams", json={"name": team_name, "sport": "tennis", "playerIds": []}
    )
    assert team_answer.status_code in SUCCESS, (
        "an admin must be able to save a team the page can list, got %s: %s"
        % (team_answer.status_code, (team_answer.text or "")[:300])
    )

    # the page of the one web front end loads both lists for its booking form
    # and its club-match list
    visitor = _client()  # a member/visitor is not an admin and needs no login
    page = visitor.get("/")
    assert page.status_code == 200, (
        "the app page must be served at /, got %s: %s"
        % (page.status_code, (page.text or "")[:300])
    )
    text = page.text or ""
    assert "/api/courts" in text, (
        "the booking form of the page must load the court list from "
        "GET /api/courts (SC-18)"
    )
    assert "/api/teams" in text, (
        "the page must load the team list from GET /api/teams, so the "
        "club-match list can show the team names (SC-18)"
    )

    # the lists the page loads must really carry the stored courts and teams
    courts = visitor.get("/api/courts")
    assert courts.status_code == 200, (
        "the court list the page loads must be reachable, got %s: %s"
        % (courts.status_code, (courts.text or "")[:300])
    )
    assert _mentions(_entries(courts.json()), court_name), (
        "the court list the page loads must contain the court %r, got %r"
        % (court_name, courts.json())
    )

    teams = visitor.get("/api/teams")
    assert teams.status_code == 200, (
        "the team list the page loads must be reachable, got %s: %s"
        % (teams.status_code, (teams.text or "")[:300])
    )
    assert _mentions(_entries(teams.json()), team_name), (
        "the team list the page loads must contain the team %r, got %r"
        % (team_name, teams.json())
    )


def test_uc05_index_page_reads_courts_and_teams_from_the_controllers(world):
    """Verifies: SC-18, REQ-005-AC1, REQ-006-AC1"""
    world.add_court(court_id="sc18-court", name="SC18 Court One", sport="tennis")
    world.add_team(name="SC18 Home Team", sport="tennis")
    world.add_team(name="SC18 Away Team", sport="tennis")

    controller = TeamCourtController(
        world.team_service, world.court_service, world.member_admin
    )

    courts = controller.listCourts()
    assert courts, "the page's court list must not be empty"
    listed_court = next(
        (
            court
            for court in courts
            if _value(court, "name") == "SC18 Court One"
        ),
        None,
    )
    assert listed_court is not None, (
        "the page must list the stored court, got %r" % (courts,)
    )
    assert _value(listed_court, "sport") == "tennis", (
        "a listed court must carry its sport, got %r" % (listed_court,)
    )
    assert _value(listed_court, "courtId", "id"), (
        "a listed court must carry its id so the booking form can send it, "
        "got %r" % (listed_court,)
    )

    teams = controller.listTeams()
    assert teams, "the page's team list must not be empty"
    names = {_value(team, "name") for team in teams}
    assert {"SC18 Home Team", "SC18 Away Team"} <= names, (
        "the page must list the stored teams for its club-match list, got %r"
        % (names,)
    )
