"""The library's catalogue."""

from book import Book
from library_repository import LibraryRepository


class Catalog:
    """Implements: UC-01, UC-05"""

    def __init__(self, repository: LibraryRepository) -> None:
        self.repository = repository

    def add_book(self, title: str, author: str) -> Book:
        """Implements: UC-01, REQ-001-AC1, REQ-001-AC2"""
        if not title.strip():
            raise ValueError("Title is required")
        return self.repository.save_book(Book(0, title, author))

    def search(self, query: str) -> list[Book]:
        """Implements: UC-05, REQ-005-AC1, REQ-005-AC2, REQ-006-AC1"""
        return self.repository.find_books(query)
