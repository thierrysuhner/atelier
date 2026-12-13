"""Fixtures shared by the system tests.

The tests talk HTTP to the deployed web front end only; the address comes from
SYSTEM_BASE_URL.  Nothing here imports the application or reads its database.
"""

import os
import sys
os.environ.setdefault("ADMIN_EMAIL", "admin@example.com")
os.environ.setdefault("ADMIN_PASSWORD", "change-me-please")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest  # noqa: E402

import system_helpers as H  # noqa: E402


@pytest.fixture(scope="session")
def admin():
    """A logged-in admin session, created once for the whole run."""
    return H.admin_browser()
