"""A registered member."""

from dataclasses import dataclass


@dataclass
class Member:
    """Implements: UC-02, UC-03"""

    id: int
    name: str
    email: str
