"""Implements: UC-06, UC-07, UC-08, UC-02"""

import json
import os
import uuid
from datetime import datetime

from booking import Booking


def _to_dict(booking: Booking) -> dict:
    return {
        "id": booking.id,
        "courtId": booking.courtId,
        "memberId": booking.memberId,
        "start": booking.start.isoformat() if booking.start else None,
        "end": booking.end.isoformat() if booking.end else None,
        "matchId": booking.matchId,
        "status": booking.status,
    }


def _from_dict(row: dict) -> Booking:
    start = row.get("start")
    end = row.get("end")
    return Booking(
        courtId=row.get("courtId", ""),
        memberId=row.get("memberId", ""),
        start=datetime.fromisoformat(start) if start else None,
        end=datetime.fromisoformat(end) if end else None,
        matchId=row.get("matchId", ""),
        status=row.get("status", ""),
        id=row.get("id", ""),
    )


class BookingRepository:
    """Implements: UC-02, UC-06, UC-07, UC-08, UC-09"""

    def __init__(self, path: str = "data/bookings.json") -> None:
        self._path = path

    def _read(self) -> list:
        if not os.path.exists(self._path):
            return []
        with open(self._path, "r", encoding="utf-8") as handle:
            try:
                return json.load(handle)
            except json.JSONDecodeError:
                return []

    def _write(self, rows: list) -> None:
        directory = os.path.dirname(self._path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(self._path, "w", encoding="utf-8") as handle:
            json.dump(rows, handle, indent=2)

    def findById(self, bookingId: str):
        """Implements: UC-07, SC-08, SC-19"""
        for row in self._read():
            if row.get("id") == bookingId:
                return _from_dict(row)
        return None

    def findByCourtAndRange(self, courtId: str, start: datetime, end: datetime):
        """Implements: UC-06, UC-08, UC-09, SC-07, SC-09, SC-10, SC-20, REQ-008-AC1, REQ-008-AC2, REQ-010-AC2, REQ-010-AC3"""
        blocking = []
        for row in self._read():
            if row.get("courtId") != courtId:
                continue
            if row.get("status") != "OPEN":
                continue
            booking = _from_dict(row)
            if booking.start is None or booking.end is None:
                continue
            if booking.start < end and booking.end > start:
                blocking.append(booking)
        return blocking

    def countOpenByMember(self, memberId: str) -> int:
        """Implements: UC-06, UC-07, SC-07, REQ-007-AC2, REQ-009-AC1"""
        return sum(
            1
            for row in self._read()
            if row.get("memberId") == memberId and row.get("status") == "OPEN"
        )

    def findOpenByMember(self, memberId: str):
        """Implements: UC-07, UC-01, UC-02, UC-04, UC-05, UC-06, UC-08, UC-09, UC-10, UC-11, UC-12, UC-13, UC-14, SC-19, REQ-028-AC1, REQ-028-AC3, REQ-019-AC1"""
        return [
            _from_dict(row)
            for row in self._read()
            if row.get("memberId") == memberId and row.get("status") == "OPEN"
        ]

    def findFutureByMember(self, memberId: str):
        """Implements: UC-02, SC-02, REQ-027-AC1"""
        now = datetime.now()
        result = []
        for row in self._read():
            if row.get("memberId") != memberId or row.get("status") != "OPEN":
                continue
            booking = _from_dict(row)
            if booking.start is not None and booking.start > now:
                result.append(booking)
        return result

    def save(self, booking: Booking) -> Booking:
        """Implements: UC-02, UC-06, UC-07, UC-08, UC-09, UC-01, UC-04, UC-05, UC-10, UC-11, UC-12, UC-13, UC-14, SC-02, SC-07, SC-08, SC-19, SC-09, SC-10, SC-20, REQ-007-AC1, REQ-010-AC1, REQ-019-AC1"""
        if booking.start is None or booking.end is None:
            raise ValueError("start and end are required")
        rows = self._read()
        if not booking.id:
            booking.id = uuid.uuid4().hex
        for index, row in enumerate(rows):
            if row.get("id") == booking.id:
                rows[index] = _to_dict(booking)
                break
        else:
            rows.append(_to_dict(booking))
        self._write(rows)
        return booking
