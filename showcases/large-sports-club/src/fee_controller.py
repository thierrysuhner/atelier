"""Implements: UC-12"""

from decimal import Decimal

from fee_record import FeeRecord
from fee_schedule import FeeSchedule
from fee_service import FeeService


def _schedule_view(schedule: FeeSchedule) -> dict:
    return {"year": schedule.year, "amount": str(schedule.amount)}


def _record_view(record: FeeRecord) -> dict:
    return {
        "memberId": record.memberId,
        "year": record.year,
        "amount": str(record.amount),
        "paid": record.paid,
        "status": "paid" if record.paid else "open",
    }


class FeeController:
    """Implements: UC-12"""

    def __init__(self, feeService: FeeService) -> None:
        self._service = feeService

    def setYearlyFee(self, year: int, amount: Decimal) -> dict:
        """Implements: UC-12, UC-01, UC-11, SC-14, REQ-017-AC1, REQ-002-AC1"""
        return _schedule_view(self._service.setYearlyFee(year, Decimal(str(amount))))

    def markPaid(self, memberId: str, year: int) -> dict:
        """Implements: UC-12, UC-01, UC-11, SC-14, REQ-017-AC3, REQ-002-AC1"""
        return _record_view(self._service.markPaid(memberId, year))

    def getFeeRecord(self, memberId: str, year: int) -> dict:
        """Implements: UC-12, UC-01, UC-11, REQ-017-AC1, REQ-017-AC2, REQ-002-AC1"""
        return _record_view(self._service.getFeeRecord(memberId, year))
