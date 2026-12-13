"""Implements: UC-14"""

import os
import zipfile
from datetime import date


class BackupService:
    """Implements: UC-14"""

    def __init__(self, dataDir: str = "data", backupDir: str = "backups") -> None:
        self._data_dir = dataDir
        self._backup_dir = backupDir

    def _backupPathFor(self, day: date) -> str:
        return os.path.join(self._backup_dir, "backup-" + day.isoformat() + ".zip")

    def createDailyBackup(self) -> str:
        """Implements: UC-14, UC-01, UC-02, UC-04, UC-05, UC-06, UC-07, UC-08, UC-09, UC-10, UC-11, UC-12, UC-13, SC-17, REQ-020-AC1, REQ-019-AC1"""
        os.makedirs(self._backup_dir, exist_ok=True)
        path = self._backupPathFor(date.today())
        if os.path.exists(path):
            return path
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            if os.path.isdir(self._data_dir):
                for name in sorted(os.listdir(self._data_dir)):
                    full = os.path.join(self._data_dir, name)
                    if os.path.isfile(full):
                        archive.write(full, arcname=name)
        return path

    def restore(self, backupPath: str) -> bool:
        """Implements: UC-14, UC-01, UC-02, UC-04, UC-05, UC-06, UC-07, UC-08, UC-09, UC-10, UC-11, UC-12, UC-13, SC-17, REQ-019-AC1, REQ-020-AC2"""
        if not backupPath:
            raise ValueError("backup path is empty")
        if not os.path.isfile(backupPath):
            raise FileNotFoundError("the backup doesn't exist")
        if not zipfile.is_zipfile(backupPath):
            raise ValueError("the backup is not readable")
        os.makedirs(self._data_dir, exist_ok=True)
        with zipfile.ZipFile(backupPath, "r") as archive:
            archive.extractall(self._data_dir)
        return True
