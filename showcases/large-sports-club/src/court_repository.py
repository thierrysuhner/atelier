"""Implements: UC-05"""

import json
import os
import uuid

from court import Court


def _to_dict(court: Court) -> dict:
    return {"id": court.id, "name": court.name, "sport": court.sport}


def _from_dict(row: dict) -> Court:
    return Court(name=row.get("name", ""), sport=row.get("sport", ""), id=row.get("id", ""))


class CourtRepository:
    """Implements: UC-05, UC-07"""

    def __init__(self, path: str = "data/courts.json") -> None:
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

    def findById(self, courtId: str):
        """Implements: UC-07, UC-09, SC-19, SC-20, REQ-028-AC1"""
        for row in self._read():
            if row.get("id") == courtId:
                return _from_dict(row)
        return None

    def findAll(self):
        """Implements: UC-05, SC-18, REQ-006-AC1"""
        return [_from_dict(row) for row in self._read()]

    def save(self, court: Court) -> Court:
        """Implements: UC-05, UC-01, UC-02, UC-04, UC-06, UC-07, UC-08, UC-09, UC-10, UC-11, UC-12, UC-13, UC-14, SC-06, REQ-006-AC1, REQ-006-AC2, REQ-019-AC1"""
        rows = self._read()
        if not court.id:
            court.id = uuid.uuid4().hex
        for index, row in enumerate(rows):
            if row.get("id") == court.id:
                rows[index] = _to_dict(court)
                break
        else:
            rows.append(_to_dict(court))
        self._write(rows)
        return court
