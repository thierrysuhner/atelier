"""Implements: UC-13"""

import json
import os
from datetime import datetime
from decimal import Decimal

from reminder import Reminder


def _to_dict(reminder: Reminder) -> dict:
    return {
        "memberId": reminder.memberId,
        "year": reminder.year,
        "memberName": reminder.memberName,
        "amount": str(reminder.amount),
        "daysOverdue": reminder.daysOverdue,
        "writtenAt": reminder.writtenAt.isoformat() if reminder.writtenAt else None,
    }


def _from_dict(row: dict) -> Reminder:
    written_at = row.get("writtenAt")
    return Reminder(
        memberId=row.get("memberId", ""),
        year=int(row.get("year", 0)),
        memberName=row.get("memberName", ""),
        amount=Decimal(str(row.get("amount", "0"))),
        daysOverdue=int(row.get("daysOverdue", 0)),
        writtenAt=datetime.fromisoformat(written_at) if written_at else None,
    )


class ReminderRepository:
    """Implements: UC-13"""

    def __init__(self, path: str = "data/reminders.json") -> None:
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

    def existsForMemberAndYear(self, memberId: str, year: int) -> bool:
        """Implements: UC-13, SC-15, REQ-026-AC1"""
        for row in self._read():
            if row.get("memberId") == memberId and int(row.get("year", 0)) == int(year):
                return True
        return False

    def save(self, reminder: Reminder) -> Reminder:
        """Implements: UC-13, UC-01, UC-02, UC-04, UC-05, UC-06, UC-07, UC-08, UC-09, UC-10, UC-11, UC-12, UC-14, SC-15, REQ-018-AC1, REQ-026-AC1, REQ-019-AC1"""
        rows = self._read()
        for row in rows:
            if row.get("memberId") == reminder.memberId and int(row.get("year", 0)) == int(reminder.year):
                raise RuntimeError("a reminder for this member and year already exists")
        rows.append(_to_dict(reminder))
        self._write(rows)
        return reminder

    def findAll(self):
        """Implements: UC-13, SC-16, REQ-018-AC2"""
        return [_from_dict(row) for row in self._read()]
