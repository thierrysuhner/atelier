"""Registers members."""

from library_repository import LibraryRepository
from member import Member


class MemberRegistry:
    """Implements: UC-02"""

    def __init__(self, repository: LibraryRepository) -> None:
        self.repository = repository

    def register(self, name: str, email: str) -> Member:
        """Implements: UC-02, REQ-002-AC1, REQ-002-AC2"""
        if self.repository.find_member_by_email(email) is not None:
            raise ValueError("Email already registered")
        return self.repository.save_member(Member(0, name, email))
