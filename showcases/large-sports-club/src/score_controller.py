"""Implements: UC-10"""

from score_service import _score_to_dict
from score_service import ScoreService


class ScoreController:
    """Implements: UC-10"""

    def __init__(self, scoreService: ScoreService) -> None:
        self._service = scoreService

    def startMatch(self, matchId: str) -> dict:
        """Implements: UC-10, UC-11, SC-11, REQ-012-AC1, REQ-012-AC3, REQ-016-AC1"""
        return self._to_view(self._service.startMatch(matchId))

    def enterPoint(self, matchId: str, side: str) -> dict:
        """Implements: UC-10, SC-11, REQ-012-AC1, REQ-012-AC3"""
        return self._to_view(self._service.enterPoint(matchId, side))

    def undoLastEntry(self, matchId: str) -> dict:
        """Implements: UC-10, SC-12, REQ-012-AC2, REQ-012-AC3"""
        return self._to_view(self._service.undoLastEntry(matchId))

    def correctResult(self, matchId: str, correctedResult: dict) -> dict:
        """Implements: UC-10, SC-12, REQ-015-AC2, REQ-012-AC3"""
        return self._to_view(self._service.correctResult(matchId, correctedResult))

    def _to_view(self, score) -> dict:
        """Builds the ScoreView of a match score state."""
        return _score_to_dict(score)
