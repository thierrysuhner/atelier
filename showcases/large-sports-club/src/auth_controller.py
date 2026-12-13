"""Implements: UC-01, UC-03"""

from auth_service import AuthService, get_current_session, require_session


class AuthController:
    """Implements: UC-01, UC-03"""

    def __init__(self, authService: AuthService) -> None:
        self._auth = authService

    def login(self, email: str, password: str) -> dict:
        """Implements: UC-01, UC-11, UC-06, SC-01, REQ-001-AC1, REQ-001-AC2, REQ-002-AC2, REQ-022-AC1, REQ-022-AC2"""
        return self._auth.login(email, password)

    def changePassword(self, newPassword: str) -> bool:
        """Implements: UC-03, SC-04, REQ-024-AC1, REQ-024-AC2"""
        session = get_current_session()
        if session is None:
            raise PermissionError("not logged in")
        require_session()
        return self._auth.changePassword(session["memberId"], newPassword)
