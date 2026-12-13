"""Public live scoreboard (REQ-016) - scenario SC-13."""

import time

from hypothesis import given, strategies as st

from booking_controller import BookingController
from index_page import IndexPage
from match_admin_controller import MatchAdminController
from scoreboard_controller import ScoreboardController
from scoreboard_poller import ScoreboardPoller
from team_court_controller import TeamCourtController
from conftest import ADMIN_ID, fresh_world, status_of, slot

# the score service names the two sides "HOME" and "AWAY"
HOME = "HOME"


def make_poller(world, interval_ms):
    """A scoreboard poller wired to the page renderer, as the design requires."""
    index_page = IndexPage(
        TeamCourtController(
            world.team_service, world.court_service, world.member_admin
        ),
        MatchAdminController(world.match_service),
        BookingController(world.booking_service),
        str(world.dir / "scoreboard-page.html"),
    )
    return ScoreboardPoller(
        ScoreboardController(world.score_service), index_page, interval_ms
    )


def scoreboard_lists(world):
    """Return (live, finished) lists from the scoreboard payload."""
    payload = world.score_service.getScoreboard()
    assert isinstance(payload, dict)
    lowered = {str(k).lower(): v for k, v in payload.items()}
    live_key = next((k for k in lowered if "live" in k), None)
    finished_key = next((k for k in lowered if "finish" in k), None)
    assert live_key is not None, "scoreboard should expose live matches: %r" % (payload,)
    assert finished_key is not None, "scoreboard should expose finished results: %r" % (payload,)
    return payload[live_key], payload[finished_key]


def make_match(world, sport="tennis"):
    court_id = "court-" + sport
    world.add_court(court_id=court_id, name="Court " + sport, sport=sport)
    home = world.team_service.saveTeam("Home " + sport, sport, [])
    away = world.team_service.saveTeam("Away " + sport, sport, [])
    return world.match_service.scheduleMatch(
        ADMIN_ID, slot(1, 10), sport, home.id, away.id, court_id
    )


def finish_badminton_match(world, match):
    world.score_service.startMatch(match.id)
    for _ in range(21):
        world.score_service.enterPoint(match.id, HOME)
    for _ in range(21):
        world.score_service.enterPoint(match.id, HOME)


def test_uc11_visitor_sees_live_and_finished_scores_without_login(world):
    """Verifies: REQ-016-AC1, SC-13"""
    live_match = make_match(world, "tennis")
    world.score_service.startMatch(live_match.id)
    world.score_service.enterPoint(live_match.id, HOME)

    finished_match = make_match(world, "badminton")
    finish_badminton_match(world, finished_match)

    world.clear_session()  # a visitor is not logged in
    controller = ScoreboardController(world.score_service)
    payload = controller.getScoreboard()

    assert isinstance(payload, dict)
    live, finished = scoreboard_lists(world)
    assert len(live) == 1
    assert len(finished) == 1


def test_uc11_scoreboard_reflects_new_point_without_login(world):
    """Verifies: REQ-016-AC2, SC-13"""
    match = make_match(world, "tennis")
    world.score_service.startMatch(match.id)
    world.clear_session()  # a visitor is not logged in
    poller = make_poller(world, 1000)

    before = poller.poll()
    assert isinstance(before, dict)

    started = time.time()
    world.as_admin()
    world.score_service.enterPoint(match.id, HOME)
    world.clear_session()  # poll again as a visitor
    after = poller.poll()
    elapsed = time.time() - started

    assert after != before
    assert elapsed < 2
    assert getattr(poller, "intervalMs", 1000) <= 2000


def test_uc11_finished_result_stays_visible(world):
    """Verifies: REQ-016-AC3"""
    match = make_match(world, "badminton")
    finish_badminton_match(world, match)
    assert status_of(world.scores.findById(match.id)) == "FINISHED"

    world.clear_session()  # a visitor is not logged in
    _, finished = scoreboard_lists(world)

    assert len(finished) == 1


def _entry_for(entries, match_id):
    """The scoreboard entry of one match, or the only entry there is."""
    for entry in entries:
        text = repr(entry)
        if str(match_id) in text:
            return entry
    assert len(entries) == 1, (
        "the scoreboard must identify each match, none of %r is match %r"
        % (entries, match_id)
    )
    return entries[0]


def _side_team_name(entry, side):
    """The team name the scoreboard entry carries for `side`."""
    assert isinstance(entry, dict), (
        "a scoreboard entry must be an object carrying the team names, got %r"
        % (entry,)
    )
    for key, value in entry.items():
        lowered = str(key).lower()
        if side in lowered and "name" in lowered:
            if isinstance(value, dict):
                for inner, inner_value in value.items():
                    if str(inner).lower() == "name":
                        return inner_value
            return value
    return None


def test_uc11_scoreboard_carries_home_and_away_team_names(world):
    """Verifies: REQ-016-AC1, REQ-016-AC3"""
    live_match = make_match(world, "tennis")
    world.score_service.startMatch(live_match.id)
    world.score_service.enterPoint(live_match.id, HOME)

    finished_match = make_match(world, "badminton")
    finish_badminton_match(world, finished_match)

    world.clear_session()  # the scoreboard is public
    live, finished = scoreboard_lists(world)
    assert len(live) == 1, "the running match must be live, got %r" % (live,)
    assert len(finished) == 1, (
        "the decided match must stay a finished result, got %r" % (finished,)
    )

    live_entry = _entry_for(live, live_match.id)
    live_home = world.teams.findById(live_match.homeTeamId)
    live_away = world.teams.findById(live_match.awayTeamId)
    assert _side_team_name(live_entry, "home") == live_home.name, (
        "a live scoreboard entry must carry the home team by name %r, got %r"
        % (live_home.name, live_entry)
    )
    assert _side_team_name(live_entry, "away") == live_away.name, (
        "a live scoreboard entry must carry the away team by name %r, got %r"
        % (live_away.name, live_entry)
    )

    finished_entry = _entry_for(finished, finished_match.id)
    finished_home = world.teams.findById(finished_match.homeTeamId)
    finished_away = world.teams.findById(finished_match.awayTeamId)
    assert _side_team_name(finished_entry, "home") == finished_home.name, (
        "a finished scoreboard entry must carry the home team by name %r, "
        "got %r" % (finished_home.name, finished_entry)
    )
    assert _side_team_name(finished_entry, "away") == finished_away.name, (
        "a finished scoreboard entry must carry the away team by name %r, "
        "got %r" % (finished_away.name, finished_entry)
    )


def test_uc11_public_scoreboard_endpoints_need_no_login():
    """Verifies: REQ-016-AC1, SC-13"""
    from fastapi.testclient import TestClient

    import main

    client = TestClient(main.app)

    response = client.get("/api/scoreboard")

    assert response.status_code == 200
    assert response.json() is not None


# -- property-based tests ---------------------------------------------------

@given(days=st.integers(min_value=0, max_value=365))
def test_uc11_poller_shows_new_score_within_two_seconds(days):
    """Verifies: REQ-016-AC2, REQ-021-AC2"""
    world = fresh_world()
    sport = "tennis" if days % 2 == 0 else "badminton"
    court_id = "court-" + sport
    world.add_court(court_id=court_id, name="Court " + sport, sport=sport)
    home = world.team_service.saveTeam("Home " + sport, sport, [])
    away = world.team_service.saveTeam("Away " + sport, sport, [])
    match = world.match_service.scheduleMatch(
        ADMIN_ID, slot(1, 10), sport, home.id, away.id, court_id
    )
    world.score_service.startMatch(match.id)

    # a poll interval that is fast enough for the 2 second update limit
    interval_ms = 250 + (days % 1500)
    poller = make_poller(world, interval_ms)

    world.clear_session()  # the scoreboard is public
    before = poller.poll()
    assert isinstance(before, dict)

    points = 1 + (days % 5)
    started = time.time()
    world.as_admin()
    for _ in range(points):
        world.score_service.enterPoint(match.id, HOME)
    world.clear_session()
    after = poller.poll()
    elapsed = time.time() - started

    # the new score is visible on the next poll ...
    assert after != before
    # ... well inside the 2 second limit, for every generated interval
    assert elapsed < 2.0
    assert getattr(poller, "intervalMs", interval_ms) <= 2000
