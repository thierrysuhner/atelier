"""Read-only list endpoints of the one web front end (REQ-022).

The booking form, the team list and the match list of the app page are filled
from the read endpoints ``GET /api/courts``, ``GET /api/teams`` and
``GET /api/matches``.  These tests drive the FastAPI application in-process
with its test client: an admin creates courts, teams and a scheduled match and
the read endpoints must hand them back with the fields the page needs.  The
three endpoints are public: a visitor without a login reaches them as well.

Every test creates its own data with unique names through the public routes, so
nothing depends on data another test left behind.
"""

import os
import uuid
from datetime import date, timedelta

from fastapi.testclient import TestClient

import auth_service
import main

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


# -- helpers -----------------------------------------------------------------

def _env(name):
    for key in (name, "SYSTEM_" + name, "SEED_" + name, "INITIAL_" + name):
        value = os.environ.get(key)
        if value:
            return value
    return None


def _session_token(session, member_id, name):
    """The token of a session dict returned by the session helper."""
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


def _forged_admin_client():
    """A test client presenting an admin session, built as a login would."""
    member_id = "api-admin-%s" % uuid.uuid4().hex[:10]
    name = "API Admin"
    session = auth_service.create_session(member_id, True, name)
    token = _session_token(session, member_id, name)
    assert token, "the session helper must return a token for an admin session"
    client = TestClient(main.app)
    for cookie_name in COOKIE_NAMES:
        client.cookies.set(cookie_name, token)
    return client


def _admin_client():
    """A test client logged in as an admin."""
    candidates = []
    email, password = _env("ADMIN_EMAIL"), _env("ADMIN_PASSWORD")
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
        client = TestClient(main.app)
        answer = client.post(
            "/login",
            json={"email": candidate_email, "password": candidate_password},
        )
        if answer.status_code in SUCCESS and client.get("/members").status_code == 200:
            return client

    # no seeded admin reachable: present an admin session, exactly as the web
    # front end does after an admin login
    client = _forged_admin_client()
    assert client.get("/members").status_code == 200, (
        "an admin session must reach the member administration the read "
        "endpoints are filled from, got %s" % client.get("/members").status_code
    )
    return client


def _entries(payload):
    """The list of entries of a read endpoint answer."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("courts", "teams", "matches", "items", "data", "results"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
        for value in payload.values():
            if isinstance(value, list):
                return value
    return None


def _field(entry, *names):
    """The value of one of `names` in an entry, ignoring the key's case."""
    if not isinstance(entry, dict):
        return None
    lowered = {str(key).lower(): value for key, value in entry.items()}
    for name in names:
        if name.lower() in lowered:
            return lowered[name.lower()]
    return None


def _side_team_name(entry, side):
    """The team name for `side` ("home" / "away") of a match entry."""
    if not isinstance(entry, dict):
        return None
    for key, value in entry.items():
        lowered = str(key).lower()
        if side in lowered and "name" in lowered:
            if isinstance(value, dict):
                return _field(value, "name")
            return value
    return None


def _created_id(answer, *names):
    """The id the write route handed back for the thing just created."""
    body = answer.json()
    if isinstance(body, dict):
        found = _field(body, *names)
        if found:
            return found
        for value in body.values():
            if isinstance(value, dict):
                found = _field(value, *names)
                if found:
                    return found
    if isinstance(body, list):
        for entry in body:
            found = _field(entry, *names)
            if found:
                return found
    return None


def _entry_showing(entries, needle):
    """The first entry whose JSON-like text mentions `needle`."""
    for entry in entries:
        text = repr(entry)
        if needle in text:
            return entry
    return None


def _unique(prefix):
    return "%s %s" % (prefix, uuid.uuid4().hex[:8])


def _create_court(admin, sport="tennis"):
    name = _unique("API Court")
    answer = admin.post("/courts", json={"name": name, "sport": sport})
    assert answer.status_code in SUCCESS, (
        "an admin must be able to save a court, got %s: %s"
        % (answer.status_code, (answer.text or "")[:300])
    )
    return name, answer


def _create_team(admin, sport="tennis"):
    name = _unique("API Team")
    answer = admin.post(
        "/teams", json={"name": name, "sport": sport, "playerIds": []}
    )
    assert answer.status_code in SUCCESS, (
        "an admin must be able to save a team, got %s: %s"
        % (answer.status_code, (answer.text or "")[:300])
    )
    return name, answer


def _match_time(days_ahead=10, hour=10):
    day = date.today() + timedelta(days=days_ahead)
    return "%sT%02d:00" % (day.isoformat(), hour)


# -- tests -------------------------------------------------------------------

def test_uc05_api_courts_returns_the_created_courts():
    """Verifies: REQ-006-AC1, REQ-022-AC2"""
    admin = _admin_client()
    name, _ = _create_court(admin, "badminton")

    answer = admin.get("/api/courts")

    assert answer.status_code == 200, (
        "GET /api/courts must answer the court list, got %s: %s"
        % (answer.status_code, (answer.text or "")[:300])
    )
    entries = _entries(answer.json())
    assert entries is not None, (
        "GET /api/courts must answer a list of courts, got %r" % (answer.json(),)
    )
    entry = _entry_showing(entries, name)
    assert entry is not None, (
        "the court %r the admin created must be in the court list, got %r"
        % (name, entries)
    )
    assert _field(entry, "id", "courtId"), (
        "a listed court must carry its id, got %r" % (entry,)
    )
    assert _field(entry, "name") == name, (
        "a listed court must carry its name, got %r" % (entry,)
    )
    assert _field(entry, "sport") == "badminton", (
        "a listed court must carry its sport, got %r" % (entry,)
    )


def test_uc04_api_teams_returns_the_created_teams():
    """Verifies: REQ-005-AC1, REQ-022-AC2"""
    admin = _admin_client()
    name, _ = _create_team(admin, "tennis")

    answer = admin.get("/api/teams")

    assert answer.status_code == 200, (
        "GET /api/teams must answer the team list, got %s: %s"
        % (answer.status_code, (answer.text or "")[:300])
    )
    entries = _entries(answer.json())
    assert entries is not None, (
        "GET /api/teams must answer a list of teams, got %r" % (answer.json(),)
    )
    entry = _entry_showing(entries, name)
    assert entry is not None, (
        "the team %r the admin created must be in the team list, got %r"
        % (name, entries)
    )
    assert _field(entry, "id", "teamId"), (
        "a listed team must carry its id, got %r" % (entry,)
    )
    assert _field(entry, "name") == name, (
        "a listed team must carry its name, got %r" % (entry,)
    )
    assert _field(entry, "sport") == "tennis", (
        "a listed team must carry its sport, got %r" % (entry,)
    )


def test_uc09_api_matches_returns_scheduled_matches_with_team_names():
    """Verifies: REQ-011-AC1, REQ-022-AC2"""
    admin = _admin_client()
    _, court_answer = _create_court(admin, "tennis")
    court_id = _created_id(court_answer, "id", "courtId")
    home_name, home_answer = _create_team(admin, "tennis")
    away_name, away_answer = _create_team(admin, "tennis")
    home_id = _created_id(home_answer, "id", "teamId")
    away_id = _created_id(away_answer, "id", "teamId")
    assert court_id and home_id and away_id, (
        "the created court and teams must be identifiable: court=%r home=%r "
        "away=%r" % (court_answer.text, home_answer.text, away_answer.text)
    )

    scheduled = admin.post(
        "/matches",
        json={
            "dateTime": _match_time(),
            "sport": "tennis",
            "homeTeamId": home_id,
            "awayTeamId": away_id,
            "courtId": court_id,
        },
    )
    assert scheduled.status_code in SUCCESS, (
        "an admin must be able to schedule a match, got %s: %s"
        % (scheduled.status_code, (scheduled.text or "")[:300])
    )

    answer = admin.get("/api/matches")

    assert answer.status_code == 200, (
        "GET /api/matches must answer the match list, got %s: %s"
        % (answer.status_code, (answer.text or "")[:300])
    )
    entries = _entries(answer.json())
    assert entries is not None, (
        "GET /api/matches must answer a list of matches, got %r" % (answer.json(),)
    )
    entry = _entry_showing(entries, home_name)
    assert entry is not None, (
        "the scheduled match with the home team %r must be in the match list, "
        "got %r" % (home_name, entries)
    )
    assert _side_team_name(entry, "home") == home_name, (
        "a listed match must carry the home team by name, got %r" % (entry,)
    )
    assert _side_team_name(entry, "away") == away_name, (
        "a listed match must carry the away team by name, got %r" % (entry,)
    )
    assert _field(entry, "sport") == "tennis", (
        "a listed match must carry its sport, got %r" % (entry,)
    )
    assert _field(entry, "status"), (
        "a listed match must carry its status, got %r" % (entry,)
    )


def test_uc05_court_and_team_lists_are_readable_without_admin_login():
    """Verifies: REQ-022-AC2, REQ-002-AC3"""
    admin = _admin_client()
    court_name, _ = _create_court(admin, "tennis")
    team_name, _ = _create_team(admin, "tennis")

    visitor = TestClient(main.app)  # a visitor without a login

    courts = visitor.get("/api/courts")
    assert courts.status_code == 200, (
        "a visitor without a login must reach the court list of the booking "
        "form (GET /api/courts), got %s: %s"
        % (courts.status_code, (courts.text or "")[:300])
    )
    assert _entry_showing(_entries(courts.json()) or [], court_name) is not None, (
        "the court list a visitor reads must contain the court %r" % (court_name,)
    )

    teams = visitor.get("/api/teams")
    assert teams.status_code == 200, (
        "a visitor without a login must reach the team list, got %s: %s"
        % (teams.status_code, (teams.text or "")[:300])
    )
    assert _entry_showing(_entries(teams.json()) or [], team_name) is not None, (
        "the team list a visitor reads must contain the team %r" % (team_name,)
    )


def test_uc09_match_list_is_readable_without_admin_login():
    """Verifies: REQ-022-AC2, REQ-002-AC3"""
    admin = _admin_client()
    _, court_answer = _create_court(admin, "tennis")
    court_id = _created_id(court_answer, "id", "courtId")
    home_name, home_answer = _create_team(admin, "tennis")
    away_name, away_answer = _create_team(admin, "tennis")
    home_id = _created_id(home_answer, "id", "teamId")
    away_id = _created_id(away_answer, "id", "teamId")
    scheduled = admin.post(
        "/matches",
        json={
            "dateTime": _match_time(days_ahead=11),
            "sport": "tennis",
            "homeTeamId": home_id,
            "awayTeamId": away_id,
            "courtId": court_id,
        },
    )
    assert scheduled.status_code in SUCCESS, (
        "an admin must be able to schedule a match, got %s: %s"
        % (scheduled.status_code, (scheduled.text or "")[:300])
    )

    visitor = TestClient(main.app)  # a visitor without a login

    answer = visitor.get("/api/matches")
    assert answer.status_code == 200, (
        "a visitor without a login must reach the match list (the page shows "
        "the club matches), got %s: %s"
        % (answer.status_code, (answer.text or "")[:300])
    )
    assert _entry_showing(_entries(answer.json()) or [], home_name) is not None, (
        "the match list a visitor reads must contain the scheduled match of "
        "%r" % (home_name,)
    )
