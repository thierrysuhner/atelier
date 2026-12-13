"""Implements: UC-09, UC-10"""

from datetime import datetime

from auth_service import require_admin
from booking_service import BookingService
from court_repository import CourtRepository
from match import Match
from match_repository import MatchRepository
from team_service import TeamService

VALID_STATUSES = ("SCHEDULED", "IN_PROGRESS", "FINISHED")
VALID_SPORTS = ("tennis", "badminton")


class MatchService:
    """Implements: UC-09, UC-10"""

    def __init__(
        self,
        matchRepository: MatchRepository,
        teamService: TeamService,
        courtRepository: CourtRepository,
        bookingService: BookingService,
    ) -> None:
        self._matches = matchRepository
        self._teams = teamService
        self._courts = courtRepository
        self._bookings = bookingService

    def scheduleMatch(
        self,
        adminId: str,
        dateTime: datetime,
        sport: str,
        homeTeamId: str,
        awayTeamId: str,
        courtId: str,
    ) -> Match:
        """Implements: UC-09, UC-08, UC-10, UC-01, UC-11, SC-10, SC-20, REQ-011-AC1, REQ-011-AC2, REQ-010-AC2, REQ-010-AC3, REQ-012-AC1, REQ-002-AC1"""
        require_admin()
        if dateTime is None or not sport or not homeTeamId or not awayTeamId or not courtId:
            raise ValueError("date and time, sport, home team, away team and court are required")
        if sport not in VALID_SPORTS:
            raise ValueError("sport is not tennis or badminton")
        if homeTeamId == awayTeamId:
            raise ValueError("home and away team must differ")
        home = self._teams.getTeam(homeTeamId)
        if home is None:
            raise LookupError("the home team doesn't exist")
        away = self._teams.getTeam(awayTeamId)
        if away is None:
            raise LookupError("the away team doesn't exist")
        if home.sport != sport or away.sport != sport:
            raise ValueError("the teams do not match the sport")
        if self._courts.findById(courtId) is None:
            raise LookupError("the court doesn't exist")
        match = Match(
            dateTime=dateTime,
            sport=sport,
            homeTeamId=homeTeamId,
            awayTeamId=awayTeamId,
            courtId=courtId,
            status="SCHEDULED",
        )
        match = self._matches.save(match)
        try:
            self._bookings.bookCourtForMatch(adminId, courtId, dateTime, match.id)
        except Exception:
            # the slot is already booked: the match insert is taken back, no match is stored
            self._matches._removeById(match.id)
            raise
        return match

    def getMatch(self, matchId: str):
        """Implements: UC-10, UC-11, SC-11, SC-13, REQ-012-AC1, REQ-016-AC1"""
        return self._matches.findById(matchId)

    def updateMatchStatus(self, matchId: str, status: str) -> Match:
        """Implements: UC-10, SC-11, SC-12, REQ-015-AC1, REQ-012-AC2"""
        if status not in VALID_STATUSES:
            raise ValueError("unknown status")
        if self._matches.findById(matchId) is None:
            raise LookupError("the match doesn't exist")
        return self._matches.updateStatus(matchId, status)

    def listMatches(self) -> list:
        """Implements: UC-09, UC-10, UC-01, UC-02, UC-04, UC-05, UC-06, UC-07, UC-08, UC-11, UC-12, UC-13, UC-14, SC-20, REQ-011-AC1, REQ-012-AC1, REQ-015-AC1, REQ-019-AC1, REQ-022-AC2"""
        entries = []
        names = self._teams.teamNames()
        courts = {court.id: court for court in self._courts.findAll()}
        for match in self._matches.findAll():
            court = courts.get(match.courtId)
            entries.append(
                {
                    "matchId": match.id,
                    "dateTime": match.dateTime.isoformat() if match.dateTime else None,
                    "sport": match.sport,
                    "status": match.status,
                    "courtId": match.courtId,
                    "courtName": court.name if court is not None else "",
                    "homeTeamId": match.homeTeamId,
                    "awayTeamId": match.awayTeamId,
                    "homeTeamName": names.get(match.homeTeamId, ""),
                    "awayTeamName": names.get(match.awayTeamId, ""),
                }
            )
        return entries

    def matchesById(self) -> dict:
        """Implements: UC-11, SC-13, REQ-016-AC1"""
        return {match.id: match for match in self._matches.findAll()}
