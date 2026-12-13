"""Implements: UC-06, UC-07, UC-08, UC-02"""

from datetime import datetime, timedelta

from auth_service import require_admin, require_session
from booking import Booking
from booking_repository import BookingRepository
from court_repository import CourtRepository

SLOT_MINUTES = 60
WINDOW_START_MINUTES = 8 * 60
WINDOW_END_MINUTES = 22 * 60
MAX_DAYS_AHEAD = 14
MAX_OPEN_BOOKINGS = 3

SLOT_ERROR = "the slot is not entirely inside 08:00-22:00 (last permitted start 21:00) or lies more than 14 days ahead"


class BookingService:
    """Implements: UC-02, UC-06, UC-07, UC-08, UC-09"""

    def __init__(self, bookingRepository: BookingRepository, courtRepository: CourtRepository) -> None:
        self._bookings = bookingRepository
        self._courts = courtRepository

    def _checkSlot(self, start: datetime) -> datetime:
        """Applies the 60-minute slot window and the 14-day horizon."""
        if not isinstance(start, datetime):
            raise ValueError("start is not a valid slot time")
        minutes = start.hour * 60 + start.minute
        if minutes < WINDOW_START_MINUTES or minutes + SLOT_MINUTES > WINDOW_END_MINUTES:
            raise ValueError(SLOT_ERROR)
        if start.date() > (datetime.now() + timedelta(days=MAX_DAYS_AHEAD)).date():
            raise ValueError(SLOT_ERROR)
        return start + timedelta(minutes=SLOT_MINUTES)

    def _checkMatchSlot(self, start: datetime) -> datetime:
        """A club match's court slot: 60 minutes, with no window or horizon of its own.
        REQ-010 puts a match only under the no-overlap rule; the 08:00-22:00 window and
        the 14 days ahead are the members' rules (REQ-007)."""
        if not isinstance(start, datetime):
            raise ValueError("start is not a valid slot time")
        return start + timedelta(minutes=SLOT_MINUTES)

    def bookCourt(self, memberId: str, courtId: str, start: datetime) -> Booking:
        """Implements: UC-06, UC-08, UC-11, UC-01, SC-07, REQ-007-AC1, REQ-007-AC2, REQ-007-AC3, REQ-007-AC4, REQ-008-AC1, REQ-008-AC2, REQ-021-AC1, REQ-025-AC1, REQ-025-AC2, REQ-002-AC3"""
        require_session()
        court = self._courts.findById(courtId)
        if court is None:
            raise LookupError("the court doesn't exist")
        end = self._checkSlot(start)
        open_count = self._bookings.countOpenByMember(memberId)
        if open_count >= MAX_OPEN_BOOKINGS:
            raise ValueError("the member already holds 3 open bookings")
        if self._bookings.findByCourtAndRange(courtId, start, end):
            raise RuntimeError("the slot is not available")
        booking = Booking(
            courtId=courtId,
            memberId=memberId,
            start=start,
            end=end,
            matchId="",
            status="OPEN",
        )
        return self._bookings.save(booking)

    def cancelBooking(self, memberId: str, bookingId: str) -> bool:
        """Implements: UC-07, SC-08, SC-19, REQ-009-AC1, REQ-009-AC2, REQ-028-AC2"""
        require_session()
        booking = self._bookings.findById(bookingId)
        if booking is None:
            raise LookupError("the booking doesn't exist")
        if booking.memberId != memberId:
            raise PermissionError("the booking belongs to another member")
        if booking.status != "OPEN":
            raise RuntimeError("the booking is already cancelled or has started")
        if booking.start is None or booking.start <= datetime.now():
            raise RuntimeError("the booking is already cancelled or has started")
        booking.status = "CANCELLED"
        self._bookings.save(booking)
        return True

    def bookCourtForMatch(self, adminId: str, courtId: str, start: datetime, matchId: str) -> Booking:
        """Implements: UC-08, UC-09, UC-06, UC-01, UC-11, SC-09, SC-10, SC-20, REQ-010-AC1, REQ-010-AC2, REQ-010-AC3, REQ-008-AC1, REQ-002-AC1"""
        require_admin()
        court = self._courts.findById(courtId)
        if court is None:
            raise LookupError("the court doesn't exist")
        if not matchId:
            raise ValueError("the match is required")
        end = self._checkMatchSlot(start)
        if self._bookings.findByCourtAndRange(courtId, start, end):
            raise RuntimeError("the slot is not available")
        booking = Booking(
            courtId=courtId,
            memberId="",
            start=start,
            end=end,
            matchId=matchId,
            status="OPEN",
        )
        return self._bookings.save(booking)

    def listMyBookings(self, memberId: str) -> list:
        """Implements: UC-07, UC-01, UC-02, UC-04, UC-05, UC-06, UC-08, UC-09, UC-10, UC-11, UC-12, UC-13, UC-14, SC-19, REQ-028-AC1, REQ-028-AC2, REQ-028-AC3, REQ-019-AC1"""
        require_session()
        entries = []
        for booking in self._bookings.findOpenByMember(memberId):
            court = self._courts.findById(booking.courtId)
            entries.append(
                {
                    "bookingId": booking.id,
                    "courtName": court.name if court is not None else "",
                    "start": booking.start.isoformat() if booking.start else None,
                    "end": booking.end.isoformat() if booking.end else None,
                }
            )
        return entries

    def cancelFutureBookingsForMember(self, memberId: str) -> int:
        """Implements: UC-02, SC-02, REQ-027-AC1"""
        cancelled = 0
        for booking in self._bookings.findFutureByMember(memberId):
            booking.status = "CANCELLED"
            self._bookings.save(booking)
            cancelled += 1
        return cancelled
