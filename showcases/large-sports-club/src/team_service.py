"""Implements: UC-04, UC-09, UC-11"""

from auth_service import require_admin
from member_repository import MemberRepository
from team import Team
from team_repository import TeamRepository

VALID_SPORTS = ("tennis", "badminton")


class TeamService:
    """Implements: UC-04, UC-09, UC-11"""

    def __init__(self, teamRepository: TeamRepository, memberRepository: MemberRepository) -> None:
        self._teams = teamRepository
        self._members = memberRepository

    def _withPlayerNames(self, team: Team) -> Team:
        """Resolves the players' names, so lists show names and not ids."""
        if team is None:
            return None
        names = []
        for playerId in team.playerIds:
            member = self._members.findById(playerId)
            names.append(member.name if member is not None else "")
        return Team(
            name=team.name,
            sport=team.sport,
            playerIds=list(team.playerIds),
            playerNames=names,
            id=team.id,
        )

    def saveTeam(self, name: str, sport: str, playerIds: list) -> Team:
        """Implements: UC-04, UC-01, UC-11, SC-05, REQ-005-AC1, REQ-005-AC2, REQ-005-AC3, REQ-002-AC1"""
        require_admin()
        if not name:
            raise ValueError("name is empty")
        if sport not in VALID_SPORTS:
            raise ValueError("sport is not tennis or badminton")
        playerIds = list(playerIds or [])
        for playerId in playerIds:
            if self._members.findById(playerId) is None:
                raise ValueError("an assigned player doesn't exist")
        teams = self._teams.findAll()
        for team in teams:
            if team.sport != sport:
                continue
            for playerId in playerIds:
                if playerId in team.playerIds:
                    raise ValueError("the member already plays in another team of the same sport")
        team = Team(name=name, sport=sport, playerIds=playerIds)
        return self._withPlayerNames(self._teams.save(team))

    def getTeam(self, teamId: str):
        """Implements: UC-09, UC-11, UC-04, SC-10, SC-20, SC-13, REQ-005-AC1, REQ-011-AC1, REQ-016-AC1"""
        return self._withPlayerNames(self._teams.findById(teamId))

    def listTeams(self) -> list:
        """Implements: UC-04, UC-05, UC-01, UC-06, UC-11, UC-02, UC-07, UC-08, UC-09, UC-10, UC-12, UC-13, UC-14, SC-05, SC-18, REQ-005-AC1, REQ-022-AC2, REQ-019-AC1"""
        return [self._withPlayerNames(team) for team in self._teams.findAll()]

    def teamNames(self) -> dict:
        """Implements: UC-09, UC-11, SC-13, SC-20, REQ-011-AC1, REQ-016-AC1"""
        # One read of the teams for lists that show names only (the scoreboard, the
        # match list): resolving every player as listTeams does isn't needed there.
        return {team.id: team.name for team in self._teams.findAll()}
