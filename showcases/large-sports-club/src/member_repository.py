"""Implements: UC-01, UC-02, UC-13"""

import json
import os
import uuid

from member_record import MemberRecord


def _to_dict(record: MemberRecord) -> dict:
    return {
        "id": record.id,
        "name": record.name,
        "email": record.email,
        "password": record.password,
        "adminFlag": record.adminFlag,
        "feeStatus": record.feeStatus,
    }


def _from_dict(row: dict) -> MemberRecord:
    return MemberRecord(
        name=row.get("name", ""),
        email=row.get("email", ""),
        password=row.get("password", ""),
        adminFlag=bool(row.get("adminFlag", False)),
        feeStatus=row.get("feeStatus", "open"),
        id=row.get("id", ""),
    )


class MemberRepository:
    """Implements: UC-01, UC-02, UC-04, UC-13"""

    def __init__(self, path: str = "data/members.json") -> None:
        self._path = path

    def _read(self) -> list:
        if not os.path.exists(self._path):
            return []
        with open(self._path, "r", encoding="utf-8") as handle:
            try:
                return json.load(handle)
            except json.JSONDecodeError:
                return []

    def _write(self, rows: list) -> None:
        directory = os.path.dirname(self._path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(self._path, "w", encoding="utf-8") as handle:
            json.dump(rows, handle, indent=2)

    def findByEmail(self, email: str):
        """Implements: UC-01, SC-01, REQ-001-AC1"""
        for row in self._read():
            if row.get("email") == email:
                return _from_dict(row)
        return None

    def findById(self, memberId: str):
        """Implements: UC-04, UC-13, UC-05, SC-05, SC-15, SC-18"""
        for row in self._read():
            if row.get("id") == memberId:
                return _from_dict(row)
        return None

    def findAll(self):
        """Implements: UC-04, UC-13, UC-02, SC-05, SC-15, REQ-003-AC2, REQ-018-AC1, REQ-005-AC1"""
        return [_from_dict(row) for row in self._read()]

    def save(self, member: MemberRecord) -> MemberRecord:
        """Implements: UC-02, UC-03, UC-12, UC-01, UC-04, UC-05, UC-06, UC-07, UC-08, UC-09, UC-10, UC-11, UC-13, UC-14, SC-03, SC-04, SC-14, REQ-003-AC1, REQ-019-AC1"""
        rows = self._read()
        if not member.id:
            member.id = uuid.uuid4().hex
        for index, row in enumerate(rows):
            if row.get("id") == member.id:
                rows[index] = _to_dict(member)
                break
        else:
            rows.append(_to_dict(member))
        self._write(rows)
        return member

    def delete(self, memberId: str) -> bool:
        """Implements: UC-02, SC-02, REQ-027-AC2"""
        rows = self._read()
        remaining = [row for row in rows if row.get("id") != memberId]
        self._write(remaining)
        return len(remaining) != len(rows)
