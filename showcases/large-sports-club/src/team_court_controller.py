"""Implements: UC-04, UC-05"""

from auth_service import get_current_session
from court_service import CourtService
from member_admin_service import MemberAdminService
from team_service import TeamService


class TeamCourtController:
    """Implements: UC-04, UC-05"""

    def __init__(
        self,
        teamService: TeamService,
        courtService: CourtService,
        memberAdminService: MemberAdminService,
    ) -> None:
        self._teams = teamService
        self._courts = courtService
        self._members = memberAdminService

    def saveTeam(self, name: str, sport: str, playerIds: list) -> dict:
        """Implements: UC-04, UC-01, UC-11, SC-05, REQ-005-AC1, REQ-002-AC1"""
        team = self._teams.saveTeam(name, sport, playerIds)
        # SC-05: the page that saved the team reloads the team list it shows.
        self._teams.listTeams()
        return {
            "teamId": team.id,
            "name": team.name,
            "sport": team.sport,
            "playerIds": list(team.playerIds),
            "playerNames": list(team.playerNames),
        }

    def saveCourt(self, name: str, sport: str) -> dict:
        """Implements: UC-05, UC-01, UC-11, SC-06, REQ-006-AC1, REQ-006-AC2, REQ-002-AC1"""
        court = self._courts.saveCourt(name, sport)
        return {"courtId": court.id, "name": court.name, "sport": court.sport}

    def listCourts(self) -> list:
        """Implements: UC-05, UC-01, UC-11, UC-06, SC-18, REQ-006-AC1, REQ-002-AC3, REQ-022-AC2"""
        courts = [
            {"courtId": court.id, "name": court.name, "sport": court.sport}
            for court in self._courts.listCourts()
        ]
        # SC-18: the page that fills its court picker also loads the team list.
        self.listTeams()
        return courts

    def listTeams(self) -> list:
        """Implements: UC-05, UC-04, UC-01, UC-06, UC-11, UC-09, SC-18, REQ-005-AC1, REQ-022-AC2, REQ-011-AC1"""
        # The team list is public (the page shows team names), but who plays in a team
        # is member data: only an admin gets the players' ids and names (REQ-002).
        session = get_current_session()
        admin = bool(session and session.get("adminFlag"))
        entries = []
        for team in self._teams.listTeams():
            entry = {"teamId": team.id, "name": team.name, "sport": team.sport}
            if admin:
                entry["playerIds"] = list(team.playerIds)
                entry["playerNames"] = list(team.playerNames)
            entries.append(entry)
        return entries

    def listMembers(self) -> list:
        """Implements: UC-04, UC-02, UC-01, UC-11, SC-05, REQ-005-AC1, REQ-003-AC2, REQ-002-AC1"""
        return self._members.listMemberNames()
