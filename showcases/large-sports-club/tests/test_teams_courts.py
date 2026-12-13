"""Team and court management (REQ-005, REQ-006) - scenarios SC-05 and SC-06."""

import pytest
from hypothesis import given, strategies as st

from team import Team
from team_court_controller import TeamCourtController

from conftest import fresh_world


def test_uc04_admin_creates_team_with_sport_and_players(world):
    """Verifies: REQ-005-AC1, SC-05"""
    alice = world.add_member("Alice", "alice@club.test")
    bob = world.add_member("Bob", "bob@club.test")

    team = world.team_service.saveTeam("Tennis A", "tennis", [alice.id, bob.id])

    assert team is not None
    stored = world.teams.findById(team.id)
    assert stored is not None
    assert stored.name == "Tennis A"
    assert stored.sport == "tennis"
    assert set(stored.playerIds) == {alice.id, bob.id}
    # the team list shows the players' names, not only their ids
    assert {"Alice", "Bob"} <= set(team.playerNames)


def test_uc04_team_list_shows_player_names(world):
    """Verifies: REQ-005-AC1"""
    alice = world.add_member("Alice", "alice@club.test")
    bob = world.add_member("Bob", "bob@club.test")
    world.team_service.saveTeam("Tennis A", "tennis", [alice.id, bob.id])

    listed = world.team_service.listTeams()
    assert len(listed) == 1
    entry = listed[0]
    assert {"Alice", "Bob"} <= set(entry.playerNames), (
        "the team list must show the players' names, got %r" % (entry.playerNames,)
    )
    assert alice.id not in entry.playerNames
    assert bob.id not in entry.playerNames


def test_uc04_admin_edits_team(world):
    """Verifies: REQ-005-AC1"""
    alice = world.add_member("Alice", "alice@club.test")
    team = world.team_service.saveTeam("Tennis A", "tennis", [alice.id])

    world.teams.save(
        Team(name="Tennis B", sport="tennis", playerIds=[alice.id], id=team.id)
    )

    stored = world.teams.findById(team.id)
    assert stored.name == "Tennis B"


def test_uc04_player_cannot_join_two_tennis_teams(world):
    """Verifies: REQ-005-AC2"""
    alice = world.add_member("Alice", "alice@club.test")
    world.team_service.saveTeam("Tennis A", "tennis", [alice.id])

    with pytest.raises(Exception):
        world.team_service.saveTeam("Tennis B", "tennis", [alice.id])


def test_uc04_player_may_join_tennis_and_badminton_team(world):
    """Verifies: REQ-005-AC3"""
    alice = world.add_member("Alice", "alice@club.test")
    world.team_service.saveTeam("Tennis A", "tennis", [alice.id])

    badminton = world.team_service.saveTeam("Badminton A", "badminton", [alice.id])

    assert badminton is not None
    stored = world.teams.findById(badminton.id)
    assert stored is not None
    assert alice.id in stored.playerIds


def test_uc04_save_team_through_controller(world):
    """Verifies: REQ-005-AC1, SC-05"""
    alice = world.add_member("Alice", "alice@club.test")
    controller = TeamCourtController(
        world.team_service, world.court_service, world.member_admin
    )

    result = controller.saveTeam("Tennis A", "tennis", [alice.id])

    assert result
    stored_teams = world.teams.findAll()
    assert len(stored_teams) == 1
    assert stored_teams[0].name == "Tennis A"
    assert alice.id in stored_teams[0].playerIds


def test_uc05_admin_creates_court_with_sport(world):
    """Verifies: REQ-006-AC1"""
    court = world.court_service.saveCourt("Court 9", "tennis")

    stored = world.courts.findById(court.id)
    assert stored is not None
    assert stored.name == "Court 9"
    assert stored.sport == "tennis"


def test_uc05_court_sport_can_be_changed(world):
    """Verifies: REQ-006-AC2, SC-06"""
    court = world.court_service.saveCourt("Court 1", "tennis")

    world.court_service.saveCourt("Court 1", "badminton")

    stored = world.courts.findById(court.id)
    assert stored is not None
    assert stored.sport == "badminton"


def test_uc05_save_court_through_controller(world):
    """Verifies: REQ-006-AC1, SC-06"""
    controller = TeamCourtController(
        world.team_service, world.court_service, world.member_admin
    )

    result = controller.saveCourt("Court 2", "badminton")

    assert result
    all_courts = world.courts.findAll()
    assert any(c.name == "Court 2" and c.sport == "badminton" for c in all_courts)


# -- property-based tests ---------------------------------------------------

@given(days=st.integers(min_value=0, max_value=365))
def test_uc04_player_in_at_most_one_team_per_sport(days):
    """Verifies: REQ-005-AC1, REQ-005-AC2, REQ-005-AC3"""
    world = fresh_world()
    member = world.add_member("Alice", "alice@club.test", admin=False)
    world.as_admin()  # admins manage teams
    sport = "tennis" if days % 2 == 0 else "badminton"
    other_sport = "badminton" if sport == "tennis" else "tennis"

    first = world.team_service.saveTeam("Team One", sport, [member.id])

    assert first is not None
    stored = world.teams.findById(first.id)
    assert stored is not None
    assert stored.sport == sport
    assert member.id in stored.playerIds

    # a second team of the same sport must not take the same player
    try:
        world.team_service.saveTeam("Team Two", sport, [member.id])
    except Exception:  # noqa: BLE001 - rejecting the assignment is acceptable
        pass
    same_sport_teams = [
        t for t in world.teams.findAll()
        if t.sport == sport and member.id in t.playerIds
    ]
    assert len(same_sport_teams) == 1

    # a team of the other sport may take the player
    second = world.team_service.saveTeam("Team Three", other_sport, [member.id])

    assert second is not None
    stored_other = world.teams.findById(second.id)
    assert stored_other is not None
    assert stored_other.sport == other_sport
    assert member.id in stored_other.playerIds

    # the member is now in exactly one team per sport
    for current_sport in (sport, other_sport):
        count = sum(
            1 for t in world.teams.findAll()
            if t.sport == current_sport and member.id in t.playerIds
        )
        assert count == 1
