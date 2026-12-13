"""Implements: UC-01, UC-02"""

from dataclasses import dataclass


@dataclass
class MemberRecord:
    """Implements: UC-01, UC-02, UC-04"""

    name: str = ""
    email: str = ""
    password: str = ""
    adminFlag: bool = False
    feeStatus: str = "open"
    id: str = ""
