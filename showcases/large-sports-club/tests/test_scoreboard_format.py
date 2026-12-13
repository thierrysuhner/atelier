"""Rendering of finished results on the public scoreboard (REQ-016).

A finished tennis set and a finished badminton game must be written as an
'N:M' pair, the finished match must show its full score and the winning team's
name, and server-supplied text such as a team name must be shown as plain text
and never interpreted as markup.
"""

import json
from collections import Counter

from hypothesis import given, strategies as st

from booking_controller import BookingController
from index_page import IndexPage
from match_admin_controller import MatchAdminController
from team_court_controller import TeamCourtController

from conftest import ADMIN_ID, fresh_world, parse_pair, slot, status_of

HOME = "HOME"
AWAY = "AWAY"


def _index_page(world):
    return IndexPage(
        TeamCourtController(
            world.team_service, world.court_service, world.member_admin
        ),
        MatchAdminController(world.match_service),
        BookingController(world.booking_service),
        str(world.dir / "app-page.html"),
    )


def _scoreboard_lists(world):
    payload = world.score_service.getScoreboard()
    assert isinstance(payload, dict)
    lowered = {str(key).lower(): value for key, value in payload.items()}
    live_key = next((key for key in lowered if "live" in key), None)
    finished_key = next((key for key in lowered if "finish" in key), None)
    assert live_key is not None, "the scoreboard must expose live matches: %r" % (payload,)
    assert finished_key is not None, (
        "the scoreboard must expose finished results: %r" % (payload,)
    )
    return payload[live_key], payload[finished_key]


def _entry_for(entries, match_id):
    for entry in entries:
        if str(match_id) in repr(entry):
            return entry
    if len(entries) == 1:
        return entries[0]
    raise AssertionError(
        "the scoreboard must identify the match %r, got %r" % (match_id, entries)
    )


def _setup_match(world, sport, home_name=None, away_name=None):
    court_id = "court-" + sport
    world.add_court(court_id=court_id, name="Court " + sport, sport=sport)
    home = world.team_service.saveTeam(home_name or ("Home " + sport), sport, [])
    away = world.team_service.saveTeam(away_name or ("Away " + sport), sport, [])
    match = world.match_service.scheduleMatch(
        ADMIN_ID, slot(1, 10), sport, home.id, away.id, court_id
    )
    world.score_service.startMatch(match.id)
    return match, home, away


def _points(world, match_id, side, count):
    for _ in range(count):
        world.score_service.enterPoint(match_id, side)


def test_uc11_finished_tennis_sets_are_rendered_as_n_colon_m(world):
    """Verifies: REQ-016-AC1, REQ-016-AC3"""
    match, home, _ = _setup_match(world, "tennis")

    # first set: four games each side, then two games for the home side -> 6:4
    for _ in range(4):
        _points(world, match.id, HOME, 4)
        _points(world, match.id, AWAY, 4)
    _points(world, match.id, HOME, 4)
    _points(world, match.id, HOME, 4)
    assert status_of(world.scores.findById(match.id)) != "FINISHED"

    # second set: six games for the home side -> 6:0 and the match is decided
    _points(world, match.id, HOME, 24)
    score = world.scores.findById(match.id)
    assert status_of(score) == "FINISHED"

    _, finished = _scoreboard_lists(world)
    entry = _entry_for(finished, match.id)
    rendered = _index_page(world).formatScore(entry)

    assert isinstance(rendered, str) and rendered.strip(), (
        "a finished match must render a score, got %r" % (rendered,)
    )
    assert "6:4" in rendered, (
        "the first finished tennis set must be written as '6:4', got %r"
        % (rendered,)
    )
    assert "6:0" in rendered, (
        "the second finished tennis set must be written as '6:0', got %r"
        % (rendered,)
    )
    assert home.name in rendered, (
        "the finished result must show the winning team's name %r, got %r"
        % (home.name, rendered)
    )


def test_uc11_finished_badminton_games_are_rendered_as_n_colon_m(world):
    """Verifies: REQ-016-AC1, REQ-016-AC3"""
    match, home, _ = _setup_match(world, "badminton")

    _points(world, match.id, HOME, 21)  # first game 21:0
    assert status_of(world.scores.findById(match.id)) != "FINISHED"
    _points(world, match.id, HOME, 21)  # second game 21:0, match decided
    assert status_of(world.scores.findById(match.id)) == "FINISHED"

    _, finished = _scoreboard_lists(world)
    entry = _entry_for(finished, match.id)
    rendered = _index_page(world).formatScore(entry)

    assert "21:0" in rendered, (
        "a finished badminton game must be written as '21:0', got %r" % (rendered,)
    )
    assert rendered.count("21:0") >= 2, (
        "the full score must show each finished badminton game, got %r"
        % (rendered,)
    )
    assert home.name in rendered, (
        "the finished result must show the winning team's name %r, got %r"
        % (home.name, rendered)
    )


def test_uc11_server_supplied_team_name_is_shown_as_plain_text(world):
    """Verifies: REQ-016-AC4"""
    markup_name = "<i>Ital</i>"
    match, home, _ = _setup_match(
        world, "badminton", home_name=markup_name, away_name="Away Club"
    )
    _points(world, match.id, HOME, 21)
    _points(world, match.id, HOME, 21)
    assert status_of(world.scores.findById(match.id)) == "FINISHED"

    _, finished = _scoreboard_lists(world)
    entry = _entry_for(finished, match.id)
    rendered = _index_page(world).formatScore(entry)

    assert markup_name not in rendered, (
        "a server-supplied team name must never be interpreted as markup, got %r"
        % (rendered,)
    )
    assert "&lt;i&gt;Ital&lt;/i&gt;" in rendered, (
        "the team name %r must be shown as escaped plain text, got %r"
        % (markup_name, rendered)
    )


# -- property-based test ----------------------------------------------------


@given(days=st.integers(min_value=0, max_value=365))
def test_uc11_finished_score_rendered_as_plain_text_for_every_generated_input(days):
    """Verifies: REQ-016-AC1, REQ-016-AC3, REQ-016-AC4"""
    world = fresh_world()
    sport = "tennis" if days % 2 == 0 else "badminton"
    home_name = "<i>Home %d</i>" % days
    away_name = "<b>Away %d</b>" % days
    court_id = "court-%s-%d" % (sport, days)

    world.add_court(court_id=court_id, name="Court %d" % days, sport=sport)
    home = world.team_service.saveTeam(home_name, sport, [])
    away = world.team_service.saveTeam(away_name, sport, [])
    match = world.match_service.scheduleMatch(
        ADMIN_ID, slot(1, 10), sport, home.id, away.id, court_id
    )
    world.score_service.startMatch(match.id)

    # home wins every game of the match: two 6:0 sets (tennis) or 21:0 games
    # a tennis match is decided only after a side has won two sets (REQ-013-AC3)
    games_to_win = 12 if sport == "tennis" else 2
    points_per_game = 4 if sport == "tennis" else 21
    for _ in range(games_to_win):
        for _ in range(points_per_game):
            world.score_service.enterPoint(match.id, HOME)

    score = world.scores.findById(match.id)
    assert status_of(score) == "FINISHED", (
        "the scoring rules must decide the match, got %r" % (score,)
    )

    _, finished = _scoreboard_lists(world)
    entry = _entry_for(finished, match.id)
    rendered = _index_page(world).formatScore(entry)
    assert isinstance(rendered, str) and rendered.strip(), (
        "a finished match must render a score, got %r" % (rendered,)
    )

    # each finished tennis set / badminton game is written as an 'N:M' pair
    pairs = score.finishedSets if sport == "tennis" else score.finishedGames
    assert pairs, "a finished match must have finished sets/games: %r" % (score,)
    expected = Counter()
    for pair in pairs:
        left, right = parse_pair(pair)
        expected["%d:%d" % (left, right)] += 1
    for label, count in expected.items():
        assert rendered.count(label) >= count, (
            "a finished set/game must be written as %r for every generated "
            "input, got %r" % (label, rendered)
        )

    # server-supplied team names are shown as plain text, never as markup
    assert "&lt;i&gt;Home %d&lt;/i&gt;" % days in rendered, (
        "the winning team name must be shown as escaped plain text, got %r"
        % (rendered,)
    )
    assert home_name not in rendered, (
        "a server-supplied name must never be interpreted as markup, got %r"
        % (rendered,)
    )
    assert away_name not in rendered, (
        "a server-supplied name must never be interpreted as markup, got %r"
        % (rendered,)
    )
    assert "<i>" not in rendered and "</i>" not in rendered, (
        "no markup may survive into the rendered scoreboard text, got %r"
        % (rendered,)
    )
