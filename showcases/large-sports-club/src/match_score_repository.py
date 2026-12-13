"""Implements: UC-10, UC-11"""

import json
import os

from match_score import MatchScore


def _number(value) -> bool:
    """A score count: an int, or a string of digits (a list or a dict isn't one)."""
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, str) and value.strip().isdigit()


def _pair(value, fallback=(0, 0)):
    """Reads a score value as a [home, away] pair; a missing value becomes the fallback.

    Only two numbers make a pair: an old badminton row keeps its finished games in
    'games' ([[21, 5], [21, 7]]), which is a list of pairs, not the running games."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return list(fallback)
    if isinstance(value, dict):
        home, away = value.get("HOME", fallback[0]), value.get("AWAY", fallback[1])
        if _number(home) and _number(away):
            return [int(home), int(away)]
        return list(fallback)
    if isinstance(value, (list, tuple)) and len(value) == 2 and all(_number(v) for v in value):
        return [int(value[0]), int(value[1])]
    return list(fallback)


def _pairs(value):
    """Reads a list of [home, away] pairs; entries that are not pairs are left out."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return []
    if not isinstance(value, (list, tuple)):
        return []
    pairs = []
    for entry in value:
        if isinstance(entry, (list, tuple)) and len(entry) >= 2:
            pairs.append([int(entry[0]), int(entry[1])])
    if not pairs and isinstance(value, list):
        for entry in value:
            if isinstance(entry, dict) and "HOME" in entry:
                pairs.append([int(entry.get("HOME", 0)), int(entry.get("AWAY", 0))])
    return pairs


def _finished(entry: dict, sport: str, field: str) -> list:
    """The finished sets (tennis) or games (badminton) of a stored state. States written
    before the pair arrays existed keep them in 'sets' (tennis) and in 'games'
    (badminton): they are read from there, so an undo doesn't lose them."""
    if field in entry:
        return _pairs(entry.get(field))
    if field == "finishedSets" and sport != "badminton":
        return _pairs(entry.get("sets"))
    if field == "finishedGames" and sport == "badminton":
        return _pairs(entry.get("games"))
    return []


def _history(entries, sport: str = ""):
    """Normalises the stored history states so an undo restores the same shapes."""
    result = []
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        result.append(
            {
                "points": _pair(entry.get("points")),
                "games": _pair(entry.get("games")),
                "finishedSets": _finished(entry, sport, "finishedSets"),
                "finishedGames": _finished(entry, sport, "finishedGames"),
                "status": entry.get("status", "IN_PROGRESS"),
                "winnerSide": entry.get("winnerSide", ""),
            }
        )
    return result


def _to_dict(score: MatchScore) -> dict:
    return {
        "matchId": score.matchId,
        "sport": score.sport,
        "status": score.status,
        "winnerSide": score.winnerSide,
        "points": list(score.points),
        "games": list(score.games),
        "finishedSets": [list(pair) for pair in score.finishedSets],
        "finishedGames": [list(pair) for pair in score.finishedGames],
        "history": list(score.history),
    }


def _from_dict(row: dict) -> MatchScore:
    sport = row.get("sport", "")
    finished_sets = _finished(row, sport, "finishedSets")
    finished_games = _finished(row, sport, "finishedGames")
    return MatchScore(
        matchId=row.get("matchId", ""),
        sport=sport,
        status=row.get("status", ""),
        winnerSide=row.get("winnerSide", ""),
        points=_pair(row.get("points")),
        games=_pair(row.get("games")),
        finishedSets=finished_sets,
        finishedGames=finished_games,
        history=_history(row.get("history", []), sport),
    )


class MatchScoreRepository:
    """Implements: UC-10, UC-11"""

    def __init__(self, path: str = "data/match_scores.json") -> None:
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
        """Implements: UC-10, SC-11, SC-12, REQ-012-AC1"""
        for row in self._read():
            if row.get("matchId") == matchId:
                return _from_dict(row)
        return None

    def findLive(self):
        """Implements: UC-11, SC-13, REQ-016-AC1"""
        return [_from_dict(row) for row in self._read() if row.get("status") == "IN_PROGRESS"]

    def findFinished(self):
        """Implements: UC-11, UC-01, UC-02, UC-04, UC-05, UC-06, UC-07, UC-08, UC-09, UC-10, UC-12, UC-13, UC-14, SC-13, REQ-016-AC1, REQ-016-AC3, REQ-019-AC1"""
        return [_from_dict(row) for row in self._read() if row.get("status") == "FINISHED"]

    def save(self, score: MatchScore) -> MatchScore:
        """Implements: UC-10, UC-01, UC-02, UC-04, UC-05, UC-06, UC-07, UC-08, UC-09, UC-11, UC-12, UC-13, UC-14, SC-11, SC-12, REQ-019-AC1, REQ-012-AC1, REQ-016-AC1"""
        rows = self._read()
        for index, row in enumerate(rows):
            if row.get("matchId") == score.matchId:
                rows[index] = _to_dict(score)
                break
        else:
            rows.append(_to_dict(score))
        self._write(rows)
        return score
