"""Implements: UC-13"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Optional


@dataclass
class Reminder:
    """Implements: UC-13"""

    memberId: str = ""
    year: int = 0
    memberName: str = ""
    amount: Decimal = Decimal("0")
    daysOverdue: int = 0
    writtenAt: Optional[datetime] = None
