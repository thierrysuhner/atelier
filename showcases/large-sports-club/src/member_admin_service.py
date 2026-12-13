"""Implements: UC-02"""

from datetime import date

from auth_service import hash_password, require_admin
from booking_service import BookingService
from fee_service import FeeService
from member_record import MemberRecord
from member_repository import MemberRepository


class MemberAdminService:
    """Implements: UC-02, UC-04"""

    def __init__(
        self,
        memberRepository: MemberRepository,
        feeService: FeeService,
        bookingService: BookingService,
    ) -> None:
        self._members = memberRepository
        self._fees = feeService
        self._bookings = bookingService

    def createMember(self, name: str, email: str, initialPassword: str, adminFlag: bool) -> MemberRecord:
        """Implements: UC-02, UC-12, UC-01, UC-11, SC-03, REQ-003-AC1, REQ-004-AC1, REQ-023-AC1, REQ-023-AC2, REQ-017-AC2, REQ-002-AC1"""
        require_admin()
        if not name or not email or not initialPassword:
            raise ValueError("name, email or initial password is empty")
        if self._members.findByEmail(email) is not None:
            raise RuntimeError("the email is already used")
        member = MemberRecord(
            name=name,
            email=email,
            password=hash_password(initialPassword),
            adminFlag=bool(adminFlag),
            feeStatus="open",
        )
        member = self._members.save(member)
        self._fees.ensureFeeRecord(member.id, date.today().year)
        return member

    def updateMember(self, memberId: str, name: str, email: str, adminFlag: bool) -> MemberRecord:
        """Implements: UC-02, UC-01, UC-11, REQ-004-AC1, REQ-002-AC1"""
        require_admin()
        member = self._members.findById(memberId)
        if member is None:
            raise LookupError("the member doesn't exist")
        if not name or not email:
            raise ValueError("name or email is empty")
        other = self._members.findByEmail(email)
        if other is not None and other.id != memberId:
            raise RuntimeError("the email is already used")
        member.name = name
        member.email = email
        member.adminFlag = bool(adminFlag)
        return self._members.save(member)

    def setAdminFlag(self, memberId: str, adminFlag: bool) -> bool:
        """Implements: UC-02, UC-01, UC-11, REQ-004-AC2, REQ-002-AC1"""
        require_admin()
        member = self._members.findById(memberId)
        if member is None:
            raise LookupError("the member doesn't exist")
        member.adminFlag = bool(adminFlag)
        self._members.save(member)
        return True

    def deleteMember(self, memberId: str) -> bool:
        """Implements: UC-02, UC-01, UC-11, SC-02, REQ-027-AC1, REQ-027-AC2, REQ-002-AC1"""
        require_admin()
        member = self._members.findById(memberId)
        if member is None:
            raise LookupError("the member doesn't exist")
        self._bookings.cancelFutureBookingsForMember(memberId)
        return self._members.delete(memberId)

    def listMemberNames(self) -> list:
        """Implements: UC-04, UC-02, UC-01, UC-11, SC-05, REQ-005-AC1, REQ-003-AC2, REQ-002-AC1"""
        require_admin()
        return [{"memberId": member.id, "name": member.name} for member in self._members.findAll()]

    def listMembers(self) -> list:
        """Implements: UC-02, UC-12, UC-01, UC-11, REQ-003-AC2, REQ-017-AC2, REQ-017-AC3, REQ-002-AC1"""
        require_admin()
        year = date.today().year
        result = []
        for member in self._members.findAll():
            record = self._fees.getFeeRecord(member.id, year)
            result.append(
                {
                    "id": member.id,
                    "name": member.name,
                    "email": member.email,
                    "adminFlag": member.adminFlag,
                    "feeStatus": "paid" if record.paid else "open",
                }
            )
        return result
