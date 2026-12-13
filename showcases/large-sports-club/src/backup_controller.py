"""Implements: UC-14"""

from auth_service import require_admin
from backup_service import BackupService


class BackupController:
    """Implements: UC-14"""

    def __init__(self, backupService: BackupService) -> None:
        self._service = backupService

    def restore(self, backupPath: str) -> bool:
        """Implements: UC-14, UC-01, UC-11, SC-17, REQ-020-AC2, REQ-002-AC1"""
        require_admin()
        return self._service.restore(backupPath)
