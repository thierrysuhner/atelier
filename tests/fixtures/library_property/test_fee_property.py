"""A property-based test of the late fee (step 29): the rule for every number of days."""

from datetime import date, timedelta

import pytest
from catalog import Catalog
from hypothesis import given
from hypothesis import strategies as st
from library_repository import LibraryRepository
from loan_service import LoanService
from member_registry import MemberRegistry


@given(days=st.integers(min_value=0, max_value=60))
def test_uc04_fee_is_half_per_day_late_and_never_negative(days):
    """Verifies: REQ-004-AC2"""
    repository = LibraryRepository()
    book = Catalog(repository).add_book("Dune", "Herbert")
    member = MemberRegistry(repository).register("Ann", "ann@example.org")
    loans = LoanService(repository)
    loan = loans.borrow(member.id, book.id)
    repository.find_loan(loan.id).due_date = date.today() - timedelta(days=days)
    fee = loans.return_book(loan.id)
    assert fee >= 0 and fee == pytest.approx(0.5 * days)
