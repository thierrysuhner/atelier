"""Handles the web requests."""

import json

from catalog import Catalog
from flask import Response
from loan_service import LoanLimitReached, LoanService, NotAvailable
from member_registry import MemberRegistry


def _json(data: dict, status: int = 200) -> Response:
    return Response(json.dumps(data), status=status, mimetype="application/json")


class LibraryController:
    """Implements: UC-01, UC-02, UC-03, UC-04, UC-05"""

    def __init__(self, catalog: Catalog, members: MemberRegistry, loans: LoanService) -> None:
        self.catalog = catalog
        self.members = members
        self.loans = loans

    def add_book(self, title: str, author: str) -> Response:
        """Implements: UC-01"""
        try:
            return _json({"id": self.catalog.add_book(title, author).id}, 201)
        except ValueError as error:
            return _json({"error": str(error)}, 400)

    def register_member(self, name: str, email: str) -> Response:
        """Implements: UC-02"""
        try:
            return _json({"id": self.members.register(name, email).id}, 201)
        except ValueError as error:
            return _json({"error": str(error)}, 400)

    def borrow(self, member_id: int, book_id: int) -> Response:
        """Implements: UC-03, SC-01"""
        try:
            loan = self.loans.borrow(member_id, book_id)
        except (NotAvailable, LoanLimitReached) as error:
            return _json({"error": str(error)}, 409)
        return _json({"id": loan.id, "due_date": loan.due_date.isoformat()}, 201)

    def return_book(self, loan_id: int) -> Response:
        """Implements: UC-04, SC-02"""
        return _json({"late_fee": self.loans.return_book(loan_id)})

    def search(self, query: str) -> Response:
        """Implements: UC-05"""
        return _json({"books": [b.title for b in self.catalog.search(query)]})
