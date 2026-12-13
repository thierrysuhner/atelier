"""Stores books, members, and loans (kept in memory in this small example)."""

from book import Book
from loan import Loan
from member import Member


class LibraryRepository:
    """Implements: UC-01, UC-02, UC-03, UC-04, UC-05"""

    def __init__(self) -> None:
        self._books: dict[int, Book] = {}
        self._members: dict[int, Member] = {}
        self._loans: dict[int, Loan] = {}

    def save_book(self, book: Book) -> Book:
        """Implements: UC-01, UC-03, UC-04, SC-01, SC-02"""
        book.id = book.id or len(self._books) + 1
        self._books[book.id] = book
        return book

    def find_book(self, book_id: int) -> Book:
        """Implements: UC-03, UC-04, SC-01, SC-02"""
        return self._books[book_id]

    def find_books(self, title_part: str) -> list[Book]:
        """Implements: UC-05"""
        part = title_part.lower()
        return [b for b in self._books.values() if part in b.title.lower()]

    def save_member(self, member: Member) -> Member:
        """Implements: UC-02"""
        member.id = member.id or len(self._members) + 1
        self._members[member.id] = member
        return member

    def find_member(self, member_id: int) -> Member:
        """Implements: UC-03, SC-01"""
        return self._members[member_id]

    def find_member_by_email(self, email: str) -> Member | None:
        """Implements: UC-02"""
        return next((m for m in self._members.values() if m.email == email), None)

    def count_open_loans(self, member_id: int) -> int:
        """Implements: UC-03, SC-01"""
        return sum(
            1 for x in self._loans.values() if x.member_id == member_id and x.returned_on is None
        )

    def find_loan(self, loan_id: int) -> Loan:
        """Implements: UC-04, SC-02"""
        return self._loans[loan_id]

    def save_loan(self, loan: Loan) -> Loan:
        """Implements: UC-03, UC-04, SC-01, SC-02"""
        loan.id = loan.id or len(self._loans) + 1
        self._loans[loan.id] = loan
        return loan
