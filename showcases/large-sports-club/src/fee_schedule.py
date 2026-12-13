"""Implements: UC-12"""

from dataclasses import dataclass
from decimal import Decimal


@dataclass
class FeeSchedule:
    """Implements: UC-12"""

    year: int = 0
    amount: Decimal = Decimal("0")
