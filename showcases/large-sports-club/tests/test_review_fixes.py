"""Fixes after the code review of PR #24 (made by hand, not by Atelier's agents).

Scores stored before the [home, away] pairs existed are still read (and undone)
correctly, a club match is not bound by the members' booking window, a tiebreak
shows its points as counts, and a corrected score must be a pair.
"""

import json

import pytest

from booking_controller import BookingController
from index_page import IndexPage
from match_admin_controller import MatchAdminController
from team_court_controller import TeamCourtController

from conftest import ADMIN_ID, slot

HOME = "HOME"


def _old_rows(world, *rows):
    """Scores as the repository wrote them before C-005: JSON strings in the fields."""
    with open(world.dir / "scores.json", "w", encoding="utf-8") as handle:
        json.dump(list(rows), handle)


def _scheduled(world, sport):
    world.add_court(court_id="c-" + sport, name="Court " + sport, sport=sport)
    home = world.team_service.saveTeam("Home " + sport, sport, [])
    away = world.team_service.saveTeam("Away " + sport, sport, [])
    return world.match_service.scheduleMatch(
        ADMIN_ID, slot(1, 10), sport, home.id, away.id, "c-" + sport
    )


def test_uc11_an_old_badminton_score_with_two_games_is_read(world):
    """Verifies: REQ-016-AC1, REQ-016-AC3"""
    match = _scheduled(world, "badminton")
    _old_rows(world, {
        "matchId": match.id, "sport": "badminton", "status": "FINISHED", "winnerSide": "HOME",
        "points": '{"HOME": 0, "AWAY": 0}', "games": "[[21, 5], [21, 7]]", "sets": "",
        "history": [],
    })
    score = world.scores.findById(match.id)
    assert score.finishedGames == [[21, 5], [21, 7]]
    assert score.points == [0, 0] and score.games == [0, 0]
    (entry,) = world.score_service.getScoreboard()["finished"]
    assert entry["finishedGames"] == [[21, 5], [21, 7]]
    assert entry["winnerTeamName"] == "Home badminton"


def test_uc10_undo_in_an_old_tennis_score_keeps_its_finished_sets(world):
    """Verifies: REQ-012-AC1, REQ-013-AC3"""
    match = _scheduled(world, "tennis")
    _old_rows(world, {
        "matchId": match.id, "sport": "tennis", "status": "IN_PROGRESS", "winnerSide": "",
        "points": '{"HOME": 2, "AWAY": 1}', "games": '{"HOME": 3, "AWAY": 2}',
        "sets": "[[6, 4]]",
        "history": [{"points": '{"HOME": 1, "AWAY": 1}', "games": '{"HOME": 3, "AWAY": 2}',
                     "sets": "[[6, 4]]", "status": "IN_PROGRESS", "winnerSide": ""}],
    })  # fmt: skip
    score = world.score_service.undoLastEntry(match.id)
    assert score.finishedSets == [[6, 4]]
    assert score.points == [1, 1] and score.games == [3, 2]
    assert world.scores.findById(match.id).finishedSets == [[6, 4]]


def test_uc10_undo_in_an_old_badminton_score_keeps_its_finished_games(world):
    """Verifies: REQ-012-AC1, REQ-014-AC3"""
    match = _scheduled(world, "badminton")
    _old_rows(world, {
        "matchId": match.id, "sport": "badminton", "status": "IN_PROGRESS", "winnerSide": "",
        "points": '{"HOME": 3, "AWAY": 0}', "games": "[[21, 5]]", "sets": "",
        "history": [{"points": '{"HOME": 2, "AWAY": 0}', "games": "[[21, 5]]", "sets": "",
                     "status": "IN_PROGRESS", "winnerSide": ""}],
    })  # fmt: skip
    score = world.score_service.undoLastEntry(match.id)
    assert score.finishedGames == [[21, 5]] and score.points == [2, 0]


@pytest.mark.parametrize("when", [slot(20, 10), slot(1, 21, 30), slot(2, 7)])
def test_uc09_a_club_match_is_not_bound_by_the_members_booking_window(world, when):
    """Verifies: REQ-010-AC3, REQ-011-AC1"""
    world.add_court(court_id="c1", sport="tennis")
    home = world.team_service.saveTeam("Home", "tennis", [])
    away = world.team_service.saveTeam("Away", "tennis", [])
    match = world.match_service.scheduleMatch(ADMIN_ID, when, "tennis", home.id, away.id, "c1")
    (booking,) = [b for b in world.bookings._read() if b.get("matchId") == match.id]
    assert booking["courtId"] == "c1"
    # the no-overlap rule still holds (REQ-010-AC2)
    other = world.team_service.saveTeam("Other", "tennis", [])
    last = world.team_service.saveTeam("Last", "tennis", [])
    with pytest.raises(RuntimeError):
        world.match_service.scheduleMatch(ADMIN_ID, when, "tennis", other.id, last.id, "c1")
    assert len(world.matches.findAll()) == 1


def _page(world):
    return IndexPage(
        TeamCourtController(world.team_service, world.court_service, world.member_admin),
        MatchAdminController(world.match_service),
        BookingController(world.booking_service),
        str(world.dir / "app-page.html"),
    )


def test_uc11_a_tiebreak_shows_its_points_as_counts(world):
    """Verifies: REQ-013-AC2, REQ-016-AC1"""
    page = _page(world)
    live = {"sport": "tennis", "status": "IN_PROGRESS", "finishedSets": [[6, 4]]}
    assert page.formatScore({**live, "games": [6, 6], "points": [5, 2]}).endswith(
        "games 6:6 tiebreak 5:2"
    )
    assert page.formatScore({**live, "games": [5, 4], "points": [4, 3]}).endswith(
        "games 5:4 points Ad:40"
    )


def test_uc10_a_corrected_score_must_be_a_pair(world):
    """Verifies: REQ-015-AC2"""
    match = _scheduled(world, "badminton")
    world.score_service.startMatch(match.id)
    for _ in range(42):
        world.score_service.enterPoint(match.id, HOME)
    with pytest.raises(ValueError):
        world.score_service.correctResult(match.id, {"points": ["x", 1]})
    corrected = world.score_service.correctResult(match.id, {"points": [0, 0], "winnerSide": "HOME"})
    assert corrected.points == [0, 0]
