"""Implements: UC-09, UC-10"""

from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass
class Match:
    """Implements: UC-09, UC-10"""

    dateTime: Optional[datetime] = None
    sport: str = ""
    homeTeamId: str = ""
    awayTeamId: str = ""
    courtId: str = ""
    status: str = ""
    id: str = ""
