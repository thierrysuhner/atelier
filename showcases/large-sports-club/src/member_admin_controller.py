"""Implements: UC-02"""

from member_admin_service import MemberAdminService
from member_record import MemberRecord


def _member_view(member: MemberRecord) -> dict:
    """The member view; only name, e-mail address, admin flag and fee status are shown."""
    return {
        "id": member.id,
        "name": member.name,
        "email": member.email,
        "adminFlag": member.adminFlag,
        "feeStatus": member.feeStatus,
    }


class MemberAdminController:
    """Implements: UC-02"""

    def __init__(self, memberAdminService: MemberAdminService) -> None:
        self._service = memberAdminService

    def createMember(self, name: str, email: str, initialPassword: str, adminFlag: bool) -> dict:
        """Implements: UC-02, UC-12, UC-01, UC-11, SC-03, REQ-004-AC1, REQ-023-AC1, REQ-017-AC2, REQ-002-AC1"""
        return _member_view(self._service.createMember(name, email, initialPassword, adminFlag))

    def updateMember(self, memberId: str, name: str, email: str, adminFlag: bool) -> dict:
        """Implements: UC-02, UC-01, UC-11, REQ-004-AC1, REQ-002-AC1"""
        return _member_view(self._service.updateMember(memberId, name, email, adminFlag))

    def setAdminFlag(self, memberId: str, adminFlag: bool) -> bool:
        """Implements: UC-02, UC-01, UC-11, REQ-004-AC2, REQ-002-AC1"""
        return self._service.setAdminFlag(memberId, adminFlag)

    def deleteMember(self, memberId: str) -> bool:
        """Implements: UC-02, UC-01, UC-11, SC-02, REQ-027-AC2, REQ-002-AC1"""
        return self._service.deleteMember(memberId)

    def listMembers(self) -> list:
        """Implements: UC-02, UC-12, UC-01, UC-11, REQ-003-AC2, REQ-027-AC2, REQ-017-AC2, REQ-017-AC3, REQ-002-AC1"""
        return list(self._service.listMembers())
