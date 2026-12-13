"""Implements: UC-02, UC-12, UC-13"""

import json
import os
from decimal import Decimal

from fee_record import FeeRecord


def _to_dict(record: FeeRecord) -> dict:
    return {
        "memberId": record.memberId,
        "year": record.year,
        "amount": str(record.amount),
        "paid": bool(record.paid),
    }


def _from_dict(row: dict) -> FeeRecord:
    return FeeRecord(
        memberId=row.get("memberId", ""),
        year=int(row.get("year", 0)),
        amount=Decimal(str(row.get("amount", "0"))),
        paid=bool(row.get("paid", False)),
    )


class FeeRepository:
    """Implements: UC-02, UC-12, UC-13"""

    def __init__(self, path: str = "data/fee_records.json") -> None:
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

    def findByMemberAndYear(self, memberId: str, year: int):
        """Implements: UC-12, REQ-017-AC2"""
        for row in self._read():
            if row.get("memberId") == memberId and int(row.get("year", 0)) == int(year):
                return _from_dict(row)
        return None

    def findOrCreate(self, memberId: str, year: int, amount: Decimal) -> FeeRecord:
        """Implements: UC-02, UC-12, UC-13, UC-01, UC-04, UC-05, UC-06, UC-07, UC-08, UC-09, UC-10, UC-11, UC-14, SC-03, SC-14, SC-15, REQ-017-AC2, REQ-019-AC1, REQ-026-AC2"""
        existing = self.findByMemberAndYear(memberId, year)
        if existing is not None:
            return existing
        record = FeeRecord(memberId=memberId, year=int(year), amount=Decimal(str(amount)), paid=False)
        return self.save(record)

    def updateAmountForYear(self, year: int, amount: Decimal) -> int:
        """Implements: UC-12, UC-01, UC-02, UC-04, UC-05, UC-06, UC-07, UC-08, UC-09, UC-10, UC-11, UC-13, UC-14, SC-14, REQ-017-AC1, REQ-019-AC1"""
        if Decimal(str(amount)) < Decimal("0"):
            raise ValueError("amount must not be negative")
        rows = self._read()
        changed = 0
        for row in rows:
            if int(row.get("year", 0)) == int(year):
                row["amount"] = str(amount)
                changed += 1
        self._write(rows)
        return changed

    def listOpenForYear(self, year: int):
        """Implements: UC-13, SC-15, REQ-018-AC1"""
        return [
            _from_dict(row)
            for row in self._read()
            if int(row.get("year", 0)) == int(year) and not bool(row.get("paid", False))
        ]

    def save(self, record: FeeRecord) -> FeeRecord:
        """Implements: UC-12, UC-01, UC-02, UC-04, UC-05, UC-06, UC-07, UC-08, UC-09, UC-10, UC-11, UC-13, UC-14, SC-14, REQ-017-AC3, REQ-019-AC1"""
        rows = self._read()
        for index, row in enumerate(rows):
            if row.get("memberId") == record.memberId and int(row.get("year", 0)) == int(record.year):
                rows[index] = _to_dict(record)
                break
        else:
            rows.append(_to_dict(record))
        self._write(rows)
        return record
