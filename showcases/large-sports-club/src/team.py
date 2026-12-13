"""Implements: UC-04, UC-09"""

from dataclasses import dataclass, field
from typing import List


@dataclass
class Team:
    """Implements: UC-04, UC-09, UC-11"""

    name: str = ""
    sport: str = ""
    playerIds: List[str] = field(default_factory=list)
    playerNames: List[str] = field(default_factory=list)
    id: str = ""
