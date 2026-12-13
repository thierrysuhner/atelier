"""Implements: UC-06, UC-07, UC-08"""

from datetime import datetime

from auth_service import require_admin, require_session
from booking import Booking
from booking_service import BookingService


def _booking_view(booking: Booking) -> dict:
    return {
        "id": booking.id,
        "courtId": booking.courtId,
        "memberId": booking.memberId,
        "start": booking.start.isoformat() if booking.start else None,
        "end": booking.end.isoformat() if booking.end else None,
        "matchId": booking.matchId,
        "status": booking.status,
    }


class BookingController:
    """Implements: UC-06, UC-07, UC-08"""

    def __init__(self, bookingService: BookingService) -> None:
        self._service = bookingService

    def bookCourt(self, courtId: str, start: datetime) -> dict:
        """Implements: UC-06, UC-01, UC-11, SC-07, REQ-007-AC1, REQ-025-AC2, REQ-022-AC2"""
        session = require_session()
        return _booking_view(self._service.bookCourt(session["memberId"], courtId, start))

    def cancelBooking(self, bookingId: str) -> bool:
        """Implements: UC-07, SC-08, SC-19, REQ-009-AC1, REQ-009-AC2, REQ-028-AC2"""
        session = require_session()
        return self._service.cancelBooking(session["memberId"], bookingId)

    def bookCourtForMatch(self, courtId: str, start: datetime, matchId: str) -> dict:
        """Implements: UC-08, UC-01, UC-11, SC-09, REQ-010-AC1, REQ-002-AC1"""
        session = require_admin()
        return _booking_view(
            self._service.bookCourtForMatch(session["memberId"], courtId, start, matchId)
        )

    def listMyBookings(self) -> list:
        """Implements: UC-07, SC-19, REQ-028-AC1, REQ-028-AC2, REQ-028-AC3"""
        session = require_session()
        return self._service.listMyBookings(session["memberId"])
