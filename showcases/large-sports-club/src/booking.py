"""Implements: UC-06, UC-07, UC-08"""

from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass
class Booking:
    """Implements: UC-06, UC-07, UC-08"""

    courtId: str = ""
    memberId: str = ""
    start: Optional[datetime] = None
    end: Optional[datetime] = None
    matchId: str = ""
    status: str = ""
    id: str = ""
