"""Implements: UC-04, UC-09"""

import json
import os
import uuid

from team import Team


def _to_dict(team: Team) -> dict:
    return {
        "id": team.id,
        "name": team.name,
        "sport": team.sport,
        "playerIds": list(team.playerIds),
    }


def _from_dict(row: dict) -> Team:
    return Team(
        name=row.get("name", ""),
        sport=row.get("sport", ""),
        playerIds=list(row.get("playerIds", [])),
        id=row.get("id", ""),
    )


class TeamRepository:
    """Implements: UC-04, UC-09"""

    def __init__(self, path: str = "data/teams.json") -> None:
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

    def findById(self, teamId: str):
        """Implements: UC-04, UC-09"""
        for row in self._read():
            if row.get("id") == teamId:
                return _from_dict(row)
        return None

    def findAll(self):
        """Implements: UC-04, REQ-005-AC1"""
        return [_from_dict(row) for row in self._read()]

    def save(self, team: Team) -> Team:
        """Implements: UC-04, UC-01, UC-02, UC-05, UC-06, UC-07, UC-08, UC-09, UC-10, UC-11, UC-12, UC-13, UC-14, SC-05, REQ-005-AC1, REQ-019-AC1"""
        rows = self._read()
        if not team.id:
            team.id = uuid.uuid4().hex
        for index, row in enumerate(rows):
            if row.get("id") == team.id:
                rows[index] = _to_dict(team)
                break
        else:
            rows.append(_to_dict(team))
        self._write(rows)
        return team
