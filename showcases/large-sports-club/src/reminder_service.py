"""Implements: UC-13"""

from datetime import date, datetime

from auth_service import require_admin
from fee_service import FeeService
from reminder import Reminder
from reminder_repository import ReminderRepository

DUE_MONTH = 3
DUE_DAY = 31


class ReminderService:
    """Implements: UC-13"""

    def __init__(self, feeService: FeeService, reminderRepository: ReminderRepository) -> None:
        self._fees = feeService
        self._reminders = reminderRepository

    def _overdueYear(self, today: date) -> int:
        """The most recent year whose due date, 31 March, has passed."""
        if today > date(today.year, DUE_MONTH, DUE_DAY):
            return today.year
        return today.year - 1

    def createOverdueReminders(self, today: date) -> int:
        """Implements: UC-13, UC-12, SC-15, REQ-018-AC1, REQ-018-AC3, REQ-017-AC2, REQ-026-AC1, REQ-026-AC2"""
        year = self._overdueYear(today)
        self._fees.ensureFeeRecordsForYear(year)
        days_overdue = (today - date(year, DUE_MONTH, DUE_DAY)).days
        written = 0
        for fee in self._fees.listOpenFeeRecords(year):
            if self._reminders.existsForMemberAndYear(fee["memberId"], year):
                continue
            reminder = Reminder(
                memberId=fee["memberId"],
                year=year,
                memberName=fee["memberName"],
                amount=fee["amount"],
                daysOverdue=days_overdue,
                writtenAt=datetime.now(),
            )
            self._reminders.save(reminder)
            written += 1
        return written

    def getReminders(self) -> list:
        """Implements: UC-13, UC-01, UC-11, SC-16, REQ-018-AC2, REQ-002-AC1"""
        require_admin()
        return self._reminders.findAll()
