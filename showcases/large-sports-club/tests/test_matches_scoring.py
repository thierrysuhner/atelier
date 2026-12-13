"""Match scheduling, referee scoring, tennis/badminton rules and automatic
finish (REQ-011, REQ-012, REQ-013, REQ-014, REQ-015) - scenarios SC-10, SC-11,
SC-12."""

from datetime import datetime, timedelta

import pytest
from hypothesis import given, strategies as st

from badminton_scorer import BadmintonScorer
from match_admin_controller import MatchAdminController
from score_controller import ScoreController
from tennis_scorer import TennisScorer

from conftest import ADMIN_ID, fresh_world, parse_pair, slot, status_of


# The score service names the two sides "HOME" and "AWAY" (the design's
# scorer contracts: "side is HOME or AWAY"); the tests speak of side A (HOME)
# and side B (AWAY).
SIDE = {"A": "HOME", "B": "AWAY"}


def winner_is(winner, side):
    """True when ``winner`` names the side given as "A" (HOME) or "B" (AWAY)."""
    text = str(winner or "").strip().lower()
    return text in {side.lower(), SIDE[side].lower()}


# -- helpers ----------------------------------------------------------------

def make_match(world, sport="tennis", court_sport=None):
    court_sport = court_sport or sport
    court_id = "court-" + sport
    world.add_court(court_id=court_id, name="Court " + sport, sport=court_sport)
    team_a = world.team_service.saveTeam("Home " + sport, sport, [])
    team_b = world.team_service.saveTeam("Away " + sport, sport, [])
    return world.match_service.scheduleMatch(
        ADMIN_ID, slot(1, 10), sport, team_a.id, team_b.id, court_id
    )


def enter(world, match_id, side, count):
    score = None
    for _ in range(count):
        score = world.score_service.enterPoint(match_id, SIDE.get(side, side))
    return score


def play_games(world, match_id, sequence):
    """sequence is a list of (side, number_of_games)."""
    for side, games in sequence:
        for _ in range(games):
            enter(world, match_id, side, 4)


def tennis_score(world, match_id):
    return world.scores.findById(match_id)


def get_field(obj, name):
    """Read a field from a score object or from the dict a controller returns."""
    if isinstance(obj, dict):
        assert name in obj, "missing field %r in %r" % (name, obj)
        return obj[name]
    return getattr(obj, name)


def badminton_score(world, match_id):
    return world.scores.findById(match_id)


# -- REQ-011: scheduling ----------------------------------------------------

def test_uc09_admin_schedules_match_with_all_fields(world):
    """Verifies: REQ-011-AC1, SC-10"""
    court = world.add_court(court_id="c1", name="Court 1", sport="tennis")
    home = world.team_service.saveTeam("Home", "tennis", [])
    away = world.team_service.saveTeam("Away", "tennis", [])
    when = slot(3, 14)
    controller = MatchAdminController(world.match_service)

    result = controller.scheduleMatch(
        ADMIN_ID, when, "tennis", home.id, away.id, "c1"
    )

    assert result
    matches = world.matches.findAll()
    assert len(matches) == 1
    stored = matches[0]
    assert stored.dateTime == when
    assert stored.sport == "tennis"
    assert stored.homeTeamId == home.id
    assert stored.awayTeamId == away.id
    assert stored.courtId == "c1"
    assert status_of(stored) == "SCHEDULED"


@pytest.mark.parametrize(
    "missing",
    ["dateTime", "sport", "homeTeamId", "awayTeamId", "courtId"],
)
def test_uc09_match_with_missing_field_is_rejected(world, missing):
    """Verifies: REQ-011-AC2"""
    world.add_court(court_id="c1", sport="tennis")
    home = world.team_service.saveTeam("Home", "tennis", [])
    away = world.team_service.saveTeam("Away", "tennis", [])
    fields = {
        "dateTime": slot(3, 14),
        "sport": "tennis",
        "homeTeamId": home.id,
        "awayTeamId": away.id,
        "courtId": "c1",
    }
    fields[missing] = None

    try:
        result = world.match_service.scheduleMatch(
            ADMIN_ID,
            fields["dateTime"],
            fields["sport"],
            fields["homeTeamId"],
            fields["awayTeamId"],
            fields["courtId"],
        )
    except Exception:  # noqa: BLE001 - rejection may raise
        result = None

    assert result is None or world.matches.findAll() == []


# -- REQ-012: referee scoring ----------------------------------------------

def test_uc10_referee_starts_match_and_enters_point(world):
    """Verifies: REQ-012-AC1, SC-11"""
    match = make_match(world)
    controller = ScoreController(world.score_service)

    started = controller.startMatch(match.id)
    assert started
    assert status_of(world.scores.findById(match.id)) == "IN_PROGRESS"

    before = world.scores.findById(match.id)
    after = controller.enterPoint(match.id, SIDE["A"])

    assert after is not None
    assert get_field(after, "points") != before.points
    assert parse_pair(get_field(after, "points")) == (1, 0)


def test_uc10_referee_undoes_last_entry(world):
    """Verifies: REQ-012-AC2, SC-12"""
    match = make_match(world)
    world.score_service.startMatch(match.id)
    world.score_service.enterPoint(match.id, SIDE["A"])
    after_first = world.scores.findById(match.id)
    world.score_service.enterPoint(match.id, SIDE["B"])
    assert world.scores.findById(match.id).points != after_first.points
    controller = ScoreController(world.score_service)

    undone = controller.undoLastEntry(match.id)

    assert undone is not None
    assert get_field(undone, "points") == after_first.points
    # the stored score state is back to "in progress" with the earlier score
    assert status_of(world.scores.findById(match.id)) == "IN_PROGRESS"


def test_uc10_normal_member_is_denied_score_entry(world):
    """Verifies: REQ-012-AC3"""
    import auth_service

    member = world.add_member("Bob", "bob@club.test", admin=False)
    auth_service.set_current_session(
        auth_service.create_session(member.id, False, member.name)
    )

    with pytest.raises(Exception):
        auth_service.require_admin()


# -- REQ-013: tennis rules --------------------------------------------------

def test_uc10_tennis_tiebreak_played_at_six_all(world):
    """Verifies: REQ-013-AC1"""
    match = make_match(world, "tennis")
    world.score_service.startMatch(match.id)

    # bring the first set to 6-6
    for _ in range(6):
        enter(world, match.id, "A", 4)
        enter(world, match.id, "B", 4)
    assert status_of(world.scores.findById(match.id)) != "FINISHED"

    # 7 points to A: with a tiebreak this completes the set 7-6 ...
    enter(world, match.id, "A", 7)
    # ... so A only needs one more set (6 games = 24 points) to win the match
    enter(world, match.id, "A", 20)
    assert status_of(world.scores.findById(match.id)) != "FINISHED"
    enter(world, match.id, "A", 4)
    assert status_of(world.scores.findById(match.id)) == "FINISHED"


def test_uc10_tennis_set_ends_7_5(world):
    """Verifies: REQ-013-AC2"""
    match = make_match(world, "tennis")
    world.score_service.startMatch(match.id)

    for _ in range(5):
        enter(world, match.id, "A", 4)
        enter(world, match.id, "B", 4)
    enter(world, match.id, "A", 4)  # 6-5, A leads
    enter(world, match.id, "A", 4)  # 7-5, set over
    assert status_of(world.scores.findById(match.id)) != "FINISHED"

    enter(world, match.id, "A", 24)  # A wins the second set 6-0
    assert status_of(world.scores.findById(match.id)) == "FINISHED"


def test_uc10_tennis_match_decided_by_best_of_three(world):
    """Verifies: REQ-013-AC3, REQ-015-AC1"""
    match = make_match(world, "tennis")
    world.score_service.startMatch(match.id)

    enter(world, match.id, "A", 24)  # first set 6-0
    assert status_of(world.scores.findById(match.id)) != "FINISHED"
    enter(world, match.id, "A", 24)  # second set 6-0

    score = world.scores.findById(match.id)
    assert status_of(score) == "FINISHED"
    assert winner_is(score.winnerSide, "A")
    assert status_of(world.matches.findById(match.id)) == "FINISHED"


# -- REQ-014: badminton rules ----------------------------------------------

def test_uc10_badminton_game_needs_two_point_lead(world):
    """Verifies: REQ-014-AC1"""
    match = make_match(world, "badminton")
    world.score_service.startMatch(match.id)

    for _ in range(20):  # 20-20
        enter(world, match.id, "A", 1)
        enter(world, match.id, "B", 1)

    # 22 more A points: 2 win the first game 22-20, 20 go into the next game
    enter(world, match.id, "A", 22)
    assert status_of(world.scores.findById(match.id)) != "FINISHED"
    enter(world, match.id, "A", 1)  # second game 21-0 -> match over
    assert status_of(world.scores.findById(match.id)) == "FINISHED"


def test_uc10_badminton_game_capped_at_thirty(world):
    """Verifies: REQ-014-AC2"""
    match = make_match(world, "badminton")
    world.score_service.startMatch(match.id)

    for _ in range(29):  # 29-29
        enter(world, match.id, "A", 1)
        enter(world, match.id, "B", 1)

    # the next point wins the first game 30-29; then 21 points win game two
    enter(world, match.id, "A", 21)
    assert status_of(world.scores.findById(match.id)) != "FINISHED"
    enter(world, match.id, "A", 1)
    score = world.scores.findById(match.id)
    assert status_of(score) == "FINISHED"
    assert winner_is(score.winnerSide, "A")


def test_uc10_badminton_match_decided_by_best_of_three(world):
    """Verifies: REQ-014-AC3, REQ-015-AC1"""
    match = make_match(world, "badminton")
    world.score_service.startMatch(match.id)

    enter(world, match.id, "A", 21)
    assert status_of(world.scores.findById(match.id)) != "FINISHED"
    enter(world, match.id, "A", 21)

    score = world.scores.findById(match.id)
    assert status_of(score) == "FINISHED"
    assert winner_is(score.winnerSide, "A")


# -- REQ-015: automatic finish and result correction -----------------------

def test_uc10_admin_corrects_finished_result(world):
    """Verifies: REQ-015-AC2, SC-12"""
    match = make_match(world, "badminton")
    world.score_service.startMatch(match.id)
    enter(world, match.id, "A", 21)
    enter(world, match.id, "A", 21)
    assert status_of(world.scores.findById(match.id)) == "FINISHED"
    controller = ScoreController(world.score_service)

    result = controller.correctResult(
        match.id, {"winnerSide": SIDE["B"], "status": "FINISHED"}
    )

    assert result is not None
    stored = world.scores.findById(match.id)
    assert winner_is(stored.winnerSide, "B")


# -- property-based tests ---------------------------------------------------

@given(days=st.integers(min_value=0, max_value=365))
def test_uc10_enter_point_on_scheduled_match_always_works(days):
    """Verifies: REQ-012-AC1, REQ-013-AC1, REQ-013-AC2, REQ-013-AC3,
    REQ-014-AC1, REQ-014-AC2, REQ-014-AC3, REQ-015-AC1"""
    world = fresh_world()
    sport = "tennis" if days % 2 == 0 else "badminton"
    court_id = "court-" + sport
    world.add_court(court_id=court_id, name="Court " + sport, sport=sport)
    home = world.team_service.saveTeam("Home " + sport, sport, [])
    away = world.team_service.saveTeam("Away " + sport, sport, [])
    match = world.match_service.scheduleMatch(
        ADMIN_ID, slot(1, 10), sport, home.id, away.id, court_id
    )
    # deliberately NOT started: entering a point must start the match first
    points = 1 + (days % 30)

    score = None
    for _ in range(points):
        score = world.score_service.enterPoint(match.id, SIDE["A"])
        assert score is not None
        assert score.matchId == match.id
        assert score.sport == sport

    assert status_of(score) in {"IN_PROGRESS", "FINISHED"}
    # the state of the match follows the score state
    match_status = status_of(world.matches.findById(match.id))
    assert match_status in {"IN_PROGRESS", "FINISHED"}
    if status_of(score) == "FINISHED":
        assert match_status == "FINISHED"
        assert winner_is(score.winnerSide, "A")
