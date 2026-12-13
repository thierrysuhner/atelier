"""Implements: UC-11"""

from score_service import ScoreService


class ScoreboardController:
    """Implements: UC-11"""

    def __init__(self, scoreService: ScoreService) -> None:
        self._service = scoreService

    def getScoreboard(self) -> dict:
        """Implements: UC-11, UC-06, UC-01, SC-13, REQ-016-AC1, REQ-016-AC2, REQ-016-AC3, REQ-021-AC2, REQ-022-AC2, REQ-002-AC3"""
        view = self._service.getScoreboard()
        for key in ("live", "finished"):
            view[key] = [
                {
                    **entry,
                    "homeTeamName": entry.get("homeTeamName", ""),
                    "awayTeamName": entry.get("awayTeamName", ""),
                }
                for entry in view.get(key, [])
            ]
        return view
