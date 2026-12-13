"""Implements: UC-09, UC-10"""

import json
import os
import uuid
from datetime import datetime

from match import Match

VALID_STATUSES = ("SCHEDULED", "IN_PROGRESS", "FINISHED")


def _to_dict(match: Match) -> dict:
    return {
        "id": match.id,
        "dateTime": match.dateTime.isoformat() if match.dateTime else None,
        "sport": match.sport,
        "homeTeamId": match.homeTeamId,
        "awayTeamId": match.awayTeamId,
        "courtId": match.courtId,
        "status": match.status,
    }


def _from_dict(row: dict) -> Match:
    date_time = row.get("dateTime")
    return Match(
        dateTime=datetime.fromisoformat(date_time) if date_time else None,
        sport=row.get("sport", ""),
        homeTeamId=row.get("homeTeamId", ""),
        awayTeamId=row.get("awayTeamId", ""),
        courtId=row.get("courtId", ""),
        status=row.get("status", ""),
        id=row.get("id", ""),
    )


class MatchRepository:
    """Implements: UC-09, UC-10"""

    def __init__(self, path: str = "data/matches.json") -> None:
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

    def findById(self, matchId: str):
        """Implements: UC-09, UC-10"""
        for row in self._read():
            if row.get("id") == matchId:
                return _from_dict(row)
        return None

    def findAll(self):
        """Implements: UC-09, SC-20, REQ-011-AC1"""
        return [_from_dict(row) for row in self._read()]

    def updateStatus(self, matchId: str, status: str) -> Match:
        """Implements: UC-10, UC-01, UC-02, UC-04, UC-05, UC-06, UC-07, UC-08, UC-09, UC-11, UC-12, UC-13, UC-14, SC-11, SC-12, REQ-015-AC1, REQ-019-AC1"""
        if status not in VALID_STATUSES:
            raise ValueError("unknown status")
        rows = self._read()
        for index, row in enumerate(rows):
            if row.get("id") == matchId:
                row["status"] = status
                rows[index] = row
                self._write(rows)
                return _from_dict(row)
        raise LookupError("the match doesn't exist")

    def save(self, match: Match) -> Match:
        """Implements: UC-09, UC-01, UC-02, UC-04, UC-05, UC-06, UC-07, UC-08, UC-10, UC-11, UC-12, UC-13, UC-14, SC-10, SC-20, REQ-011-AC1, REQ-019-AC1"""
        rows = self._read()
        if not match.id:
            match.id = uuid.uuid4().hex
        for index, row in enumerate(rows):
            if row.get("id") == match.id:
                rows[index] = _to_dict(match)
                break
        else:
            rows.append(_to_dict(match))
        self._write(rows)
        return match

    def _removeById(self, matchId: str) -> None:
        """Takes a match row back out, so a refused court booking leaves no match behind (REQ-010-AC3)."""
        rows = self._read()
        self._write([row for row in rows if row.get("id") != matchId])
