"""Implements: UC-02, UC-12, UC-13"""

from datetime import date
from decimal import Decimal

from fee_record import FeeRecord
from fee_repository import FeeRepository
from fee_schedule import FeeSchedule
from fee_schedule_repository import FeeScheduleRepository
from member_record import MemberRecord
from member_repository import MemberRepository
from auth_service import require_admin


class FeeService:
    """Implements: UC-02, UC-12, UC-13"""

    def __init__(
        self,
        feeScheduleRepository: FeeScheduleRepository,
        feeRepository: FeeRepository,
        memberRepository: MemberRepository,
    ) -> None:
        self._schedules = feeScheduleRepository
        self._fees = feeRepository
        self._members = memberRepository

    def _amountForYear(self, year: int) -> Decimal:
        schedule = self._schedules.findSchedule(year)
        if schedule is None:
            return Decimal("0")
        return Decimal(str(schedule.amount))

    def setYearlyFee(self, year: int, amount: Decimal) -> FeeSchedule:
        """Implements: UC-12, UC-01, UC-11, SC-14, REQ-017-AC1, REQ-002-AC1"""
        require_admin()
        if year is None or int(year) <= 0:
            raise ValueError("year is invalid")
        if Decimal(str(amount)) < Decimal("0"):
            raise ValueError("amount must not be negative")
        schedule = FeeSchedule(year=int(year), amount=Decimal(str(amount)))
        self._schedules.saveSchedule(schedule)
        self._fees.updateAmountForYear(int(year), Decimal(str(amount)))
        return schedule

    def ensureFeeRecord(self, memberId: str, year: int) -> FeeRecord:
        """Implements: UC-02, UC-12, UC-13, UC-01, UC-04, UC-05, UC-06, UC-07, UC-08, UC-09, UC-10, UC-11, UC-14, SC-03, REQ-017-AC1, REQ-017-AC2, REQ-018-AC1, REQ-026-AC2, REQ-019-AC1"""
        member = self._members.findById(memberId)
        if member is None:
            raise LookupError("the member doesn't exist")
        amount = self._amountForYear(int(year))
        record = self._fees.findOrCreate(memberId, int(year), amount)
        if int(year) == date.today().year:
            member.feeStatus = "paid" if record.paid else "open"
            self._members.save(member)
        return record

    def ensureFeeRecordsForYear(self, year: int) -> int:
        """Implements: UC-13, UC-12, UC-01, UC-02, UC-04, UC-05, UC-06, UC-07, UC-08, UC-09, UC-10, UC-11, UC-14, SC-15, REQ-017-AC2, REQ-018-AC1, REQ-026-AC2, REQ-019-AC1"""
        members = self._members.findAll()
        amount = self._amountForYear(int(year))
        created = 0
        for member in members:
            existing = self._fees.findByMemberAndYear(member.id, int(year))
            if existing is not None:
                continue
            self._fees.findOrCreate(member.id, int(year), amount)
            created += 1
        return created

    def listOpenFeeRecords(self, year: int) -> list:
        """Implements: UC-13, SC-15, REQ-018-AC1, REQ-018-AC2"""
        result = []
        for record in self._fees.listOpenForYear(int(year)):
            member = self._members.findById(record.memberId)
            result.append(
                {
                    "memberId": record.memberId,
                    "memberName": member.name if member is not None else "",
                    "amount": record.amount,
                    "year": record.year,
                    "paid": record.paid,
                }
            )
        return result

    def markPaid(self, memberId: str, year: int) -> FeeRecord:
        """Implements: UC-12, UC-02, UC-01, UC-11, SC-14, REQ-017-AC3, REQ-003-AC2, REQ-002-AC1"""
        require_admin()
        member = self._members.findById(memberId)
        if member is None:
            raise LookupError("the member doesn't exist")
        amount = self._amountForYear(int(year))
        record = self._fees.findOrCreate(memberId, int(year), amount)
        record.paid = True
        self._fees.save(record)
        if int(year) == date.today().year:
            member.feeStatus = "paid"
            self._members.save(member)
        return record

    def getFeeRecord(self, memberId: str, year: int) -> FeeRecord:
        """Implements: UC-12, REQ-017-AC1, REQ-017-AC2, REQ-017-AC3"""
        return self.ensureFeeRecord(memberId, int(year))
