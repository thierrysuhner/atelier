"""Implements: UC-13"""

import logging
from datetime import date

from reminder_service import ReminderService

logger = logging.getLogger(__name__)


class ReminderJob:
    """Implements: UC-13"""

    def __init__(self, reminderService: ReminderService, runAt: str = "02:00") -> None:
        self.runAt = runAt
        self._service = reminderService

    def runDaily(self) -> int:
        """Implements: UC-13, REQ-018-AC1, REQ-018-AC3"""
        try:
            return self._service.createOverdueReminders(date.today())
        except Exception:
            logger.exception("the daily reminder run failed and is retried the next day")
            return 0
