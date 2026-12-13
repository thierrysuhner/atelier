"""One lending of a book to a member."""

from dataclasses import dataclass
from datetime import date


@dataclass
class Loan:
    """Implements: UC-03, UC-04"""

    id: int
    book_id: int
    member_id: int
    due_date: date
    returned_on: date | None = None
    late_fee: float = 0.0
