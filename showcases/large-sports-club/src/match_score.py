"""Implements: UC-10, UC-11"""

from dataclasses import dataclass, field
from typing import List


def _default_pair() -> List[int]:
    return [0, 0]


@dataclass
class MatchScore:
    """Implements: UC-10, UC-11"""

    matchId: str = ""
    sport: str = ""
    status: str = ""
    winnerSide: str = ""
    points: List[int] = field(default_factory=_default_pair)
    games: List[int] = field(default_factory=_default_pair)
    finishedSets: List[List[int]] = field(default_factory=list)
    finishedGames: List[List[int]] = field(default_factory=list)
    history: List[dict] = field(default_factory=list)
