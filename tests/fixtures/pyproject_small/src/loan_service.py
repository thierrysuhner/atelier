"""Lends books."""

from loan_repository import LoanRepository


class LoanService:
    def __init__(self, repo: LoanRepository, limit: int = 3) -> None:
        self.repo = repo
        self.limit = limit

    def borrow(self, loan_id: int, title: str) -> str:
        if self.repo.count() >= self.limit:
            raise ValueError("Loan limit reached")
        return self.repo.save(loan_id, title)

    @staticmethod
    def describe(title: str) -> str:
        return title.upper()
