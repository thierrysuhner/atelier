"""Access guards on the admin GET pages of the one web front end (REQ-002).

These tests drive the FastAPI application in-process with its test client: a
visitor without a session must be told to log in (401) and a logged-in normal
member must be denied (403) for every admin page.  They cover the guarded
member-admin page and the admin forms for teams, courts, matches, fees and
backup (UC-02, UC-04, UC-05, UC-09, UC-12, UC-14).
"""

import os
import uuid

import pytest
from fastapi.testclient import TestClient

import auth_service
import main

SUCCESS = (200, 201, 204, 302, 303, 307, 308)

PAGES = (
    "/teams/new",
    "/courts/new",
    "/matches/new",
    "/fees/schedule",
    "/backup",
)


def _env(name):
    for key in (name, "SYSTEM_" + name, "SEED_" + name, "INITIAL_" + name):
        value = os.environ.get(key)
        if value:
            return value
    return None


def _admin_client():
    """A test client logged in as an admin, or None when none is available."""
    candidates = []
    email, password = _env("ADMIN_EMAIL"), _env("ADMIN_PASSWORD")
    if email and password:
        candidates.append((email, password))
    candidates.extend(
        [
            ("admin@example.com", "change-me-please"),
            ("admin@example.com", "admin"),
            ("admin@club.test", "admin123"),
        ]
    )
    for candidate_email, candidate_password in candidates:
        client = TestClient(main.app)
        answer = client.post(
            "/login",
            json={"email": candidate_email, "password": candidate_password},
        )
        if answer.status_code in SUCCESS and client.get("/members").status_code == 200:
            return client

    # no seeded admin: create the first account through the member form
    client = TestClient(main.app)
    email = "guard.bootstrap.%s@club.test" % uuid.uuid4().hex[:10]
    password = "pw-" + uuid.uuid4().hex[:12]
    created = client.post(
        "/members",
        json={
            "name": "Guard Bootstrap",
            "email": email,
            "initialPassword": password,
            "adminFlag": True,
        },
    )
    if created.status_code in SUCCESS:
        answer = client.post("/login", json={"email": email, "password": password})
        if answer.status_code in SUCCESS and client.get("/members").status_code == 200:
            return client
    return None


def _session_token(session, member_id, name):
    if not isinstance(session, dict):
        return session if isinstance(session, str) else None
    for key in ("token", "sessionToken", "sessionId", "id"):
        value = session.get(key)
        if isinstance(value, str) and value:
            return value
    for value in session.values():
        if isinstance(value, str) and value not in (member_id, name):
            return value
    return None


def _member_client():
    """A test client logged in as a normal member (never an admin)."""
    admin = _admin_client()
    if admin is not None:
        email = "guard.member.%s@club.test" % uuid.uuid4().hex[:10]
        password = "pw-" + uuid.uuid4().hex[:12]
        created = admin.post(
            "/members",
            json={
                "name": "Guard Member",
                "email": email,
                "initialPassword": password,
                "adminFlag": False,
            },
        )
        assert created.status_code in SUCCESS, (
            "the admin must be able to create a normal member, got %s: %s"
            % (created.status_code, (created.text or "")[:300])
        )
        member = TestClient(main.app)
        answer = member.post("/login", json={"email": email, "password": password})
        assert answer.status_code in SUCCESS, (
            "the created normal member must be able to log in, got %s: %s"
            % (answer.status_code, (answer.text or "")[:300])
        )
        return member

    # last resort when the deployment has no reachable admin: build the
    # member's session through the public session helper and present it as a
    # cookie, exactly as the web front end does after a login
    member_id = "guard-member-%s" % uuid.uuid4().hex[:10]
    name = "Guard Member"
    session = auth_service.create_session(member_id, False, name)
    token = _session_token(session, member_id, name)
    assert token, "the session helper must return a token for a member session"
    member = TestClient(main.app)
    for cookie_name in (
        "session",
        "session_token",
        "sessionToken",
        "sessionId",
        "sid",
        "token",
        "auth",
    ):
        member.cookies.set(cookie_name, token)
    return member


@pytest.mark.parametrize("path", PAGES)
def test_uc02_visitor_is_told_to_log_in_on_an_admin_page(path):
    """Verifies: REQ-002-AC1"""
    visitor = TestClient(main.app)

    answer = visitor.get(path)

    assert answer.status_code == 401, (
        "a visitor without a login session must not reach %s and must be told "
        "to log in (401), got %s: %s"
        % (path, answer.status_code, (answer.text or "")[:300])
    )


@pytest.mark.parametrize("path", PAGES)
def test_uc02_normal_member_is_denied_an_admin_page(path):
    """Verifies: REQ-002-AC1"""
    member = _member_client()
    # the session really is a normal member: the member list is already denied
    assert member.get("/members").status_code == 403, (
        "the test session must be a normal member without the admin flag"
    )

    answer = member.get(path)

    assert answer.status_code == 403, (
        "a logged-in member without the admin flag must not reach %s (403), "
        "got %s: %s" % (path, answer.status_code, (answer.text or "")[:300])
    )
