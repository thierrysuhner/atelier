"""Implements: UC-13"""

from reminder import Reminder
from reminder_service import ReminderService


def _reminder_view(reminder: Reminder) -> dict:
    return {
        "memberId": reminder.memberId,
        "memberName": reminder.memberName,
        "year": reminder.year,
        "amount": str(reminder.amount),
        "daysOverdue": reminder.daysOverdue,
        "writtenAt": reminder.writtenAt.isoformat() if reminder.writtenAt else None,
    }


class ReminderController:
    """Implements: UC-13"""

    def __init__(self, reminderService: ReminderService) -> None:
        self._service = reminderService

    def getReminders(self) -> list:
        """Implements: UC-13, UC-01, UC-11, SC-16, REQ-018-AC2, REQ-002-AC1"""
        return [_reminder_view(reminder) for reminder in self._service.getReminders()]
