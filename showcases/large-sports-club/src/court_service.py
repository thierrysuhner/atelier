"""Implements: UC-05"""

from court import Court
from court_repository import CourtRepository
from auth_service import require_admin

VALID_SPORTS = ("tennis", "badminton")


class CourtService:
    """Implements: UC-05, UC-07"""

    def __init__(self, courtRepository: CourtRepository) -> None:
        self._courts = courtRepository

    def saveCourt(self, name: str, sport: str) -> Court:
        """Implements: UC-05, UC-01, UC-11, SC-06, REQ-006-AC1, REQ-006-AC2, REQ-002-AC1"""
        require_admin()
        if not name:
            raise ValueError("name is empty")
        if sport not in VALID_SPORTS:
            raise ValueError("sport is not a single valid sport")
        existing = next(
            (c for c in self._courts.findAll() if c.name == name), None
        )
        court = Court(name=name, sport=sport, id=existing.id if existing else "")
        return self._courts.save(court)

    def listCourts(self) -> list:
        """Implements: UC-05, UC-01, UC-02, UC-04, UC-06, UC-07, UC-08, UC-09, UC-10, UC-11, UC-12, UC-13, UC-14, SC-18, REQ-006-AC1, REQ-019-AC1, REQ-022-AC2, REQ-002-AC3"""
        return self._courts.findAll()
