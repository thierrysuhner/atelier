"""Implements: UC-01, UC-03"""

import contextvars
import hashlib
import os
import secrets
from typing import Optional

from member_repository import MemberRepository

# Every login creates its own session with its own token. The token travels in an
# HttpOnly cookie and each request looks its own session up by that token, so two
# visitors never share a login.
_SESSIONS: dict = {}

# The session of the request currently being handled; None means a visitor.
_CURRENT_SESSION: contextvars.ContextVar = contextvars.ContextVar("current_session", default=None)


def hash_password(password: str) -> str:
    """Salted hash used for the MemberRecord.password field."""
    salt = os.urandom(16).hex()
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000).hex()
    return salt + "$" + digest


def verify_password(password: str, stored: str) -> bool:
    """Checks a submitted password against the stored salted hash."""
    if not stored or "$" not in stored:
        return False
    salt, digest = stored.split("$", 1)
    check = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000).hex()
    return secrets.compare_digest(check, digest)


def create_session(memberId: str, adminFlag: bool, name: str = "") -> dict:
    """Creates a new session with its own token and registers it."""
    session = {
        "token": secrets.token_urlsafe(32),
        "memberId": memberId,
        "adminFlag": bool(adminFlag),
        "name": name,
    }
    _SESSIONS[session["token"]] = session
    return session


def get_session(token: Optional[str]) -> Optional[dict]:
    """Returns the session belonging to a token, or None when the token is unknown."""
    if not token:
        return None
    return _SESSIONS.get(token)


def set_current_session(session: Optional[dict]):
    """Makes a session the session of the request being handled; returns a reset token."""
    return _CURRENT_SESSION.set(session)


def reset_current_session(token) -> None:
    """Restores the session the request started with."""
    _CURRENT_SESSION.reset(token)


def get_current_session() -> Optional[dict]:
    """Returns the session of the request being handled or None for a visitor."""
    return _CURRENT_SESSION.get()


def require_session() -> dict:
    """Refuses the call when the request carries no valid session."""
    session = _CURRENT_SESSION.get()
    if session is None:
        raise PermissionError("not logged in")
    return session


def require_admin() -> dict:
    """Refuses the call when the caller is not an admin."""
    session = require_session()
    if not session.get("adminFlag"):
        raise PermissionError("not an admin")
    return session


class AuthService:
    """Implements: UC-01, UC-03"""

    def __init__(self, memberRepository: MemberRepository) -> None:
        self._members = memberRepository

    def login(self, email: str, password: str) -> dict:
        """Implements: UC-01, UC-11, SC-01, REQ-001-AC1, REQ-001-AC2, REQ-002-AC2"""
        if not email or not password:
            raise ValueError("email or password is empty")
        member = self._members.findByEmail(email)
        if member is None or not verify_password(password, member.password):
            raise ValueError("unknown email or wrong password")
        return create_session(member.id, member.adminFlag, member.name)

    def changePassword(self, memberId: str, newPassword: str) -> bool:
        """Implements: UC-03, SC-04, REQ-024-AC1, REQ-024-AC2"""
        if not newPassword:
            raise ValueError("new password is empty")
        member = self._members.findById(memberId)
        if member is None:
            raise LookupError("the member doesn't exist")
        member.password = hash_password(newPassword)
        self._members.save(member)
        return True

    def isAdmin(self, memberId: str) -> bool:
        """Implements: UC-01, UC-11, REQ-002-AC1"""
        member = self._members.findById(memberId)
        return bool(member is not None and member.adminFlag)
