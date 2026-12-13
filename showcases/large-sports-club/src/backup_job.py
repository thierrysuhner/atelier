"""Implements: UC-14"""

import logging

from backup_service import BackupService

logger = logging.getLogger(__name__)


class BackupJob:
    """Implements: UC-14"""

    def __init__(self, backupService: BackupService, runAt: str = "03:00") -> None:
        self.runAt = runAt
        self._service = backupService

    def runDaily(self) -> str:
        """Implements: UC-14, REQ-020-AC1"""
        try:
            return self._service.createDailyBackup()
        except Exception:
            logger.exception("the daily backup failed and is retried the next day")
            return ""
