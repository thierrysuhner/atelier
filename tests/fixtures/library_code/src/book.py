"""A book in the catalogue."""

from dataclasses import dataclass


@dataclass
class Book:
    """Implements: UC-01, UC-03, UC-04, UC-05"""

    id: int
    title: str
    author: str
    on_loan: bool = False
