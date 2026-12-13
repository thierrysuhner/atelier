"""System tests for the controls of the one web front end (REQ-022, REQ-011,
REQ-012, REQ-015, REQ-017, REQ-020, REQ-007, REQ-016).

Everything the club does is reached through one web front end (REQ-022-AC2),
so the page the front end serves must not only exist but also expose the
controls for the functions that already have routes: create/start/score/undo/
correct a club match, mark a fee paid, list backups and restore one, pick a
court when booking, and show team names on the scoreboard.

The tests only speak HTTP to the deployed front end; every test creates its own
members, courts and teams with random names, so nothing depends on data that
another test left behind.
"""

import json
import os
import re
import sys
import uuid
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import system_helpers as H  # noqa: E402
from system_helpers import SUCCESS, Browser, json_body  # noqa: E402


def _ids_offered_for(page_text, label):
    """The ids the page itself pairs with `label` (a court or team name).

    The front end may render the picker's options straight into the page
    (option values, data attributes) or embed the list it fills the picker
    with as JSON, so both shapes are read.
    """
    text = page_text or ""
    ids = set()
    for match in re.finditer(r"<option\b([^>]*)>(.*?)</option>", text, re.S | re.I):
        shown = re.sub(r"<[^>]+>", "", match.group(2))
        if label not in shown:
            continue
        for found in re.finditer(r"value\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", match.group(1)):
            value = found.group(1) or found.group(2)
            if value:
                ids.add(value)
    escaped = re.escape(label)
    for pattern in (
        r'data-(?:court|team|player)-id="([^"]+)"[^>]*>\s*' + escaped,
        r'value="([^"]+)"[^>]*>\s*' + escaped,
    ):
        ids.update(re.findall(pattern, text))
    # an embedded list entry for the item: the id inside the same object
    for chunk in re.findall(r"\{[^{}]*" + escaped + r"[^{}]*\}", text):
        for found in re.finditer(
            r'"(?:id|courtId|teamId)"\s*:\s*"([^"]+)"', chunk
        ):
            ids.add(found.group(1))
    return ids


def _court_offered_by_api(browser, name):
    """The id of the court `name` in /api/courts, the picker's data source."""
    answer = browser.get("/api/courts")
    assert answer.status == 200, (
        "the court picker's data source (/api/courts) must answer, got %s: %s"
        % (answer.status, (answer.text or "")[:300])
    )
    body = json_body(answer)
    queue = [body]
    while queue:
        node = queue.pop(0)
        if isinstance(node, dict):
            if node.get("name") == name:
                found = node.get("id") or node.get("courtId")
                if found:
                    return str(found)
            queue.extend(node.values())
        elif isinstance(node, list):
            queue.extend(node)
    return None


def test_system_uc22_root_serves_the_app_page(admin):
    """Verifies: REQ-022-AC2"""
    visitor = Browser()

    home = visitor.get("/")
    assert home.status != 404, (
        "the one web front end must serve its app page at /, not a not-found "
        "answer, got %s: %s" % (home.status, (home.text or "")[:300])
    )
    assert home.status in (200, 302, 307, 401, 403), (
        "GET / must answer with the app page or a login redirect/denial, got %s: %s"
        % (home.status, (home.text or "")[:300])
    )

    page = admin.get("/")
    assert page.status == 200, (
        "the one web front end must serve its app page at / to a logged-in "
        "user, got %s: %s" % (page.status, (page.text or "")[:300])
    )
    assert (page.text or "").strip(), (
        "the app page at / must not be an empty answer, got %r"
        % ((page.text or "")[:300],)
    )
    assert "not found" not in (page.text or "").lower(), (
        "GET / must serve the app page, not a not-found answer, got %s"
        % (page.text or "")[:300]
    )

    # the pages that served before still serve
    login = visitor.get("/login")
    assert login.status == 200, (
        "the login page must still serve, got %s: %s"
        % (login.status, (login.text or "")[:300])
    )
    assert 'type="password"' in login.text, (
        "the login page must still offer the password field, got %s"
        % (login.text or "")[:300]
    )

    scoreboard = visitor.get("/scoreboard")
    assert scoreboard.status == 200, (
        "the scoreboard page must still serve, got %s: %s"
        % (scoreboard.status, (scoreboard.text or "")[:300])
    )
    assert "score" in scoreboard.text.lower(), (
        "the scoreboard page must still show scores, got %s"
        % (scoreboard.text or "")[:300]
    )


def test_system_uc22_app_page_exposes_club_match_controls(admin):
    """Verifies: REQ-011-AC1, REQ-012-AC1, REQ-012-AC2, REQ-015-AC2, REQ-022-AC2"""
    page = admin.get("/")
    assert page.status == 200, (
        "the board must reach the app page, got %s: %s"
        % (page.status, (page.text or "")[:300])
    )
    text = page.text or ""

    # the club-match controls are wired to the routes that already exist
    for fragment, what in (
        ("/matches", "create a club match"),
        ("/start", "start a match as referee"),
        ("/points", "enter a point for a side"),
        ("/undo", "undo the last entry"),
        ("/result", "correct a finished result"),
    ):
        assert fragment in text, (
            "the app page must expose a control to %s (route fragment %r), got %s"
            % (what, fragment, text[:600])
        )


def _answers(browser, *paths):
    """The answers of `paths`, in the order they were asked for."""
    return [(path, browser.get(path)) for path in paths]


def _first_with(answers, needle, ignore_case=False):
    """The first (path, text) whose text contains `needle`, or (None, None)."""
    for path, answer in answers:
        text = answer.text or ""
        haystack = text.lower() if ignore_case else text
        wanted = needle.lower() if ignore_case else needle
        if wanted in haystack:
            return path, text
    return None, None


def test_system_uc22_fee_area_offers_a_mark_paid_control(admin):
    """Verifies: REQ-017-AC3, REQ-004-AC1, REQ-022-AC2"""
    email, password = H.create_member(admin, "Page Paid Member")
    ident = H.member_id(admin, email)
    assert ident, "the member list must identify the created member"
    year = date.today().year

    answers = _answers(
        admin, "/fees/%s/%d" % (ident, year), "/fees/schedule", "/"
    )
    for path, answer in answers:
        assert answer.status == 200, (
            "the board must reach the fee area (%s), got %s: %s"
            % (path, answer.status, (answer.text or "")[:300])
        )

    path, text = _first_with(answers, "/paid")
    assert path is not None, (
        "the fee area must offer a control that marks a member's fee as paid "
        "for the year (route fragment '/paid'), got %s"
        % [(p, (a.text or "")[:200]) for p, a in answers]
    )


def test_system_uc22_backup_area_lists_backups_and_offers_a_restore_control(admin):
    """Verifies: REQ-020-AC1, REQ-020-AC2, REQ-022-AC2"""
    answers = _answers(admin, "/backup", "/")
    for path, answer in answers:
        assert answer.status == 200, (
            "the board must reach the backup area (%s), got %s: %s"
            % (path, answer.status, (answer.text or "")[:300])
        )

    path, text = _first_with(answers, "/backup/restore")
    assert path is not None, (
        "the backup area must offer a restore action (route fragment "
        "'/backup/restore'), got %s"
        % [(p, (a.text or "")[:200]) for p, a in answers]
    )
    lowered = text.lower()
    assert "backuppath" in lowered or 'name="path"' in lowered or "<select" in lowered, (
        "the restore action must let the board pick which backup to restore "
        "(a picker or path control), got %s" % text[:600]
    )


def test_system_uc22_booking_form_offers_a_court_picker_with_court_names(admin):
    """Verifies: REQ-007-AC1, REQ-022-AC2, API-49, API-70"""
    court_name = "Picker Court %s" % uuid.uuid4().hex[:8]
    court = H.create_court(admin, "tennis", name=court_name)
    assert court, "the created court must be identifiable"

    email, password = H.create_member(admin, "Picker Member")
    member, login_answer = H.login(email, password)
    assert login_answer.status in SUCCESS, (
        "the member should log in, got %s: %s"
        % (login_answer.status, (login_answer.text or "")[:300])
    )

    answers = _answers(member, "/bookings/new", "/")
    for path, answer in answers:
        assert answer.status == 200, (
            "the member must reach the booking form (%s), got %s: %s"
            % (path, answer.status, (answer.text or "")[:300])
        )

    # the booking form must carry a court picker control
    picker = re.compile(
        r"<(?:select|input|datalist)\b[^>]*(?:id|name)\s*=\s*[\"']?"
        r"(?:bookingCourtId|courtId)[\"'\s>]",
        re.I,
    )
    picker_pages = [
        answer.text or "" for _, answer in answers if picker.search(answer.text or "")
    ]
    assert picker_pages, (
        "the booking form must offer a court picker (a select or input named "
        "courtId/bookingCourtId), got %s"
        % [(p, (a.text or "")[:400]) for p, a in answers]
    )

    # the courts the picker offers must be the club's courts, by name and id
    picked = _court_offered_by_api(member, court_name)
    assert picked, (
        "the booking form's court picker must offer the courts by name, so a "
        "picked court can be booked; the court %r is not offered, /api/courts "
        "answers %s"
        % (
            court_name,
            member.get("/api/courts").text[:600],
        )
    )

    for text in picker_pages:
        offered = _ids_offered_for(text, court_name)
        if offered:
            assert picked in offered, (
                "the booking form's court picker must carry the court id %r as "
                "the value it offers for %r, got %s"
                % (picked, court_name, sorted(offered))
            )

    booked = H.book(member, picked, H.future_slot(2, 16))
    assert booked.status in SUCCESS, (
        "booking the court picked from the booking form's court picker must be "
        "accepted, got %s: %s" % (booked.status, (booked.text or "")[:300])
    )


def test_system_uc22_courts_and_teams_are_listed_on_their_pages(admin):
    """Verifies: REQ-005-AC1, REQ-006-AC1, REQ-022-AC2"""
    court_name = "Listed Court %s" % uuid.uuid4().hex[:8]
    H.create_court(admin, "badminton", name=court_name)

    team_name = "Listed Team %s" % uuid.uuid4().hex[:8]
    H.create_team(admin, team_name, "tennis")

    court_answers = _answers(admin, "/courts/new", "/bookings/new", "/")
    for path, answer in court_answers:
        assert answer.status == 200, (
            "the board must reach the court area (%s), got %s: %s"
            % (path, answer.status, (answer.text or "")[:300])
        )
    path, _ = _first_with(court_answers, court_name)
    assert path is not None, (
        "the existing courts must be listed by name, %r is missing: %s"
        % (court_name, [(p, (a.text or "")[:300]) for p, a in court_answers])
    )

    team_answers = _answers(admin, "/teams/new", "/")
    for path, answer in team_answers:
        assert answer.status == 200, (
            "the board must reach the team area (%s), got %s: %s"
            % (path, answer.status, (answer.text or "")[:300])
        )
    path, _ = _first_with(team_answers, team_name)
    assert path is not None, (
        "the existing teams must be listed by name, %r is missing: %s"
        % (team_name, [(p, (a.text or "")[:300]) for p, a in team_answers])
    )


def test_system_uc22_live_scoreboard_shows_team_names(admin):
    """Verifies: REQ-016-AC1"""
    sport = "tennis"
    court = H.create_court(admin, sport)
    home_name = "Name Home %s" % uuid.uuid4().hex[:8]
    away_name = "Name Away %s" % uuid.uuid4().hex[:8]
    home = H.create_team(admin, home_name, sport)
    away = H.create_team(admin, away_name, sport)
    match = H.schedule_match(admin, home, away, court, sport, days=6, hour=9)

    started = H.post(admin, "/matches/%s/start" % match, {})
    assert started.status in SUCCESS, (
        "starting the match should succeed, got %s: %s"
        % (started.status, (started.text or "")[:300])
    )
    point = H.post(admin, "/matches/%s/points" % match, {"side": "HOME"})
    assert point.status in SUCCESS, (
        "entering a point should succeed, got %s: %s"
        % (point.status, (point.text or "")[:300])
    )

    visitor = Browser()
    page = visitor.get("/scoreboard")
    assert page.status == 200, (
        "a visitor without a login must get the scoreboard, got %s: %s"
        % (page.status, (page.text or "")[:300])
    )

    data = visitor.get("/api/scoreboard")
    assert data.status == 200, (
        "the scoreboard must answer the poll, got %s: %s"
        % (data.status, (data.text or "")[:300])
    )
    payload = data.text or ""
    assert home_name in payload, (
        "the live scoreboard must show the home team by name, %r is missing: %s"
        % (home_name, payload[:800])
    )
    assert away_name in payload, (
        "the live scoreboard must show the away team by name, %r is missing: %s"
        % (away_name, payload[:800])
    )
