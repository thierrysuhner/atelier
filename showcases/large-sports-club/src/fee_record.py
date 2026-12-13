"""Implements: UC-02, UC-12, UC-13"""

from dataclasses import dataclass
from decimal import Decimal


@dataclass
class FeeRecord:
    """Implements: UC-02, UC-12, UC-13"""

    memberId: str = ""
    year: int = 0
    amount: Decimal = Decimal("0")
    paid: bool = False
