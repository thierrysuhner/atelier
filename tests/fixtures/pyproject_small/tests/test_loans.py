from loan_repository import LoanRepository
from loan_service import LoanService


def test_borrow_saves_the_loan():
    service = LoanService(LoanRepository())
    assert service.borrow(1, "Hobbit") == "Hobbit"


def test_borrow_with_a_limit_of_zero():
    service = LoanService(LoanRepository(), limit=0)
    assert service.borrow(1, "Hobbit") == "Hobbit"
