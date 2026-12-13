"""Hand-written tests for the library example: one per acceptance criterion and scenario."""

from datetime import date, timedelta

import pytest
from catalog import Catalog
from library_repository import LibraryRepository
from loan_service import LoanLimitReached, LoanService, NotAvailable
from member_registry import MemberRegistry


@pytest.fixture
def library():
    repository = LibraryRepository()
    return repository, Catalog(repository), MemberRegistry(repository), LoanService(repository)


def test_uc01_add_book(library):
    """Verifies: REQ-001-AC1"""
    _, catalog, _, _ = library
    book = catalog.add_book("Dune", "Herbert")
    assert book.id and not book.on_loan and catalog.search("dune") == [book]


def test_uc01_empty_title_is_refused(library):
    """Verifies: REQ-001-AC2"""
    with pytest.raises(ValueError, match="Title is required"):
        library[1].add_book("  ", "Herbert")


def test_uc02_register_member(library):
    """Verifies: REQ-002-AC1"""
    assert library[2].register("Ann", "ann@example.org").id


def test_uc02_email_only_once(library):
    """Verifies: REQ-002-AC2"""
    library[2].register("Ann", "ann@example.org")
    with pytest.raises(ValueError):
        library[2].register("Other", "ann@example.org")


def test_uc03_borrow_for_fourteen_days(library):
    """Verifies: REQ-003-AC1, SC-01"""
    repository, catalog, members, loans = library
    book, member = catalog.add_book("Dune", "H"), members.register("Ann", "a@example.org")
    loan = loans.borrow(member.id, book.id)
    assert (loan.due_date - date.today()).days == 14
    assert repository.find_book(book.id).on_loan


def test_uc03_book_on_loan_is_refused(library):
    """Verifies: REQ-003-AC2"""
    _, catalog, members, loans = library
    book = catalog.add_book("Dune", "H")
    loans.borrow(members.register("Ann", "a@example.org").id, book.id)
    with pytest.raises(NotAvailable, match="Not available"):
        loans.borrow(members.register("Bob", "b@example.org").id, book.id)


def test_uc03_fourth_loan_is_refused(library):
    """Verifies: REQ-003-AC3"""
    _, catalog, members, loans = library
    member = members.register("Ann", "a@example.org")
    books = [catalog.add_book(f"Book {n}", "A") for n in range(4)]
    for book in books[:3]:
        loans.borrow(member.id, book.id)
    with pytest.raises(LoanLimitReached, match="Loan limit reached"):
        loans.borrow(member.id, books[3].id)


def test_uc04_returned_book_is_available(library):
    """Verifies: REQ-004-AC1, SC-02"""
    repository, catalog, members, loans = library
    book, member = catalog.add_book("Dune", "H"), members.register("Ann", "a@example.org")
    loan = loans.borrow(member.id, book.id)
    assert loans.return_book(loan.id) == 0
    assert not repository.find_book(book.id).on_loan


def test_uc04_late_fee(library):
    """Verifies: REQ-004-AC2"""
    repository, catalog, members, loans = library
    book, member = catalog.add_book("Dune", "H"), members.register("Ann", "a@example.org")
    loan = loans.borrow(member.id, book.id)
    repository.find_loan(loan.id).due_date = date.today() - timedelta(days=3)
    assert loans.return_book(loan.id) == pytest.approx(1.5)


def test_uc05_search_ignores_case(library):
    """Verifies: REQ-005-AC1"""
    book = library[1].add_book("The Hobbit", "T")
    assert library[1].search("hob") == [book]


def test_uc05_no_match_is_empty(library):
    """Verifies: REQ-005-AC2"""
    assert library[1].search("nothing") == []


def test_uc05_search_is_fast(library):
    """Verifies: REQ-006-AC1"""
    import time

    for n in range(10_000):
        library[1].add_book(f"Book {n}", "A")
    started = time.monotonic()
    library[1].search("Book 9999")
    assert time.monotonic() - started < 1
