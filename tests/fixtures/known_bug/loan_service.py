"""Lending and returning books."""

from datetime import date, timedelta

from library_repository import LibraryRepository
from loan import Loan


class NotAvailable(Exception):
    """The book is on loan."""


class LoanLimitReached(Exception):
    """The member already has the maximum number of open loans."""


class LoanService:
    """Implements: UC-03, UC-04"""

    def __init__(self, repository: LibraryRepository) -> None:
        self.repository = repository
        self.loan_days = 14
        self.max_open_loans = 3
        self.fee_per_day = 0.40

    def borrow(self, member_id: int, book_id: int) -> Loan:
        """Implements: UC-03, SC-01, REQ-003-AC1, REQ-003-AC2, REQ-003-AC3"""
        self.repository.find_member(member_id)
        book = self.repository.find_book(book_id)
        if book.on_loan:
            raise NotAvailable("Not available")
        if self.repository.count_open_loans(member_id) >= self.max_open_loans:
            raise LoanLimitReached("Loan limit reached")
        due = date.today() + timedelta(days=self.loan_days)
        loan = self.repository.save_loan(Loan(0, book_id, member_id, due))
        book.on_loan = True
        self.repository.save_book(book)
        return loan

    def return_book(self, loan_id: int) -> float:
        """Implements: UC-04, SC-02, REQ-004-AC1, REQ-004-AC2"""
        loan = self.repository.find_loan(loan_id)
        book = self.repository.find_book(loan.book_id)
        loan.returned_on = date.today()
        late_days = max((loan.returned_on - loan.due_date).days, 0)
        loan.late_fee = late_days * self.fee_per_day
        self.repository.save_loan(loan)
        book.on_loan = False
        self.repository.save_book(book)
        return loan.late_fee
