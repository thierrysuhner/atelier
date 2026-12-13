"""Implements: UC-12"""

import json
import os
from decimal import Decimal

from fee_schedule import FeeSchedule


def _to_dict(schedule: FeeSchedule) -> dict:
    return {"year": schedule.year, "amount": str(schedule.amount)}


def _from_dict(row: dict) -> FeeSchedule:
    return FeeSchedule(year=int(row.get("year", 0)), amount=Decimal(str(row.get("amount", "0"))))


class FeeScheduleRepository:
    """Implements: UC-12"""

    def __init__(self, path: str = "data/fee_schedules.json") -> None:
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

    def findSchedule(self, year: int):
        """Implements: UC-02, UC-13, UC-12, SC-03, SC-15, REQ-017-AC1"""
        for row in self._read():
            if int(row.get("year", 0)) == int(year):
                return _from_dict(row)
        return None

    def saveSchedule(self, schedule: FeeSchedule) -> FeeSchedule:
        """Implements: UC-12, UC-01, UC-02, UC-04, UC-05, UC-06, UC-07, UC-08, UC-09, UC-10, UC-11, UC-13, UC-14, SC-14, REQ-017-AC1, REQ-019-AC1"""
        if Decimal(str(schedule.amount)) < Decimal("0"):
            raise ValueError("amount must not be negative")
        rows = self._read()
        for index, row in enumerate(rows):
            if int(row.get("year", 0)) == int(schedule.year):
                rows[index] = _to_dict(schedule)
                break
        else:
            rows.append(_to_dict(schedule))
        self._write(rows)
        return schedule
