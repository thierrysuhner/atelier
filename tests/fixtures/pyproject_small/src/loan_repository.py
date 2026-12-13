"""Stores loans."""


class LoanRepository:
    def __init__(self) -> None:
        self.loans: dict[int, str] = {}

    def save(self, loan_id: int, title: str) -> str:
        self.loans[loan_id] = title
        return title

    def count(self) -> int:
        return len(self.loans)
