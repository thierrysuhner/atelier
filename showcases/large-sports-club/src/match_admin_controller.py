"""Implements: UC-09"""

from datetime import datetime

from match import Match
from match_service import MatchService


def _match_view(match: Match) -> dict:
    return {
        "id": match.id,
        "dateTime": match.dateTime.isoformat() if match.dateTime else None,
        "sport": match.sport,
        "homeTeamId": match.homeTeamId,
        "awayTeamId": match.awayTeamId,
        "courtId": match.courtId,
        "status": match.status,
    }


class MatchAdminController:
    """Implements: UC-09"""

    def __init__(self, matchService: MatchService) -> None:
        self._service = matchService

    def scheduleMatch(
        self,
        adminId: str,
        dateTime: datetime,
        sport: str,
        homeTeamId: str,
        awayTeamId: str,
        courtId: str,
    ) -> dict:
        """Implements: UC-09, UC-08, UC-01, UC-11, SC-10, SC-20, REQ-011-AC1, REQ-011-AC2, REQ-010-AC2, REQ-010-AC3, REQ-002-AC1"""
        match = self._service.scheduleMatch(
            adminId, dateTime, sport, homeTeamId, awayTeamId, courtId
        )
        # SC-20: the page that scheduled the match reloads the match list it shows.
        self.listMatches()
        return _match_view(match)

    def listMatches(self) -> list:
        """Implements: UC-09, UC-01, UC-06, UC-11, UC-02, UC-04, UC-05, UC-07, UC-08, UC-10, UC-12, UC-13, UC-14, SC-20, REQ-011-AC1, REQ-022-AC2, REQ-019-AC1"""
        return self._service.listMatches()
