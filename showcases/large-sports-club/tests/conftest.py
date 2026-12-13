"""Shared fixtures and small helpers for the test suite.

Tests only use the public signatures of the service classes and the
repositories.  Every test builds its own world inside ``tmp_path`` so that no
data is shared between tests.
"""

import os
import json
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

import auth_service

# the member id of the session World.as_admin() creates
ADMIN_ID = "bootstrap-admin"
from badminton_scorer import BadmintonScorer
from booking import Booking
from booking_repository import BookingRepository
from booking_service import BookingService
from court import Court
from court_repository import CourtRepository
from court_service import CourtService
from fee_record import FeeRecord
from fee_repository import FeeRepository
from fee_schedule import FeeSchedule
from fee_schedule_repository import FeeScheduleRepository
from fee_service import FeeService
from match_repository import MatchRepository
from match_score_repository import MatchScoreRepository
from member_admin_service import MemberAdminService
from member_record import MemberRecord
from member_repository import MemberRepository
from reminder_repository import ReminderRepository
from score_service import ScoreService
from tennis_scorer import TennisScorer
from team_repository import TeamRepository
from team_service import TeamService
from match_service import MatchService


@pytest.fixture(autouse=True)
def _clean_session():
    """Make sure no session leaks from one test into another."""
    yield
    auth_service.set_current_session(None)


def slot(days_ahead: int, hour: int, minute: int = 0) -> datetime:
    """A naive local datetime ``days_ahead`` days from now at the given time."""
    base = datetime.now().replace(minute=0, second=0, microsecond=0)
    base = base + timedelta(days=days_ahead)
    return base.replace(hour=hour, minute=minute)


class World:
    """All repositories and services sharing one temporary data directory."""

    def __init__(self, tmp_path):
        self.dir = tmp_path
        tmp_path.mkdir(parents=True, exist_ok=True)

        def path(name):
            return str(tmp_path / name)

        self.members = MemberRepository(path("members.json"))
        self.teams = TeamRepository(path("teams.json"))
        self.courts = CourtRepository(path("courts.json"))
        self.bookings = BookingRepository(path("bookings.json"))
        self.matches = MatchRepository(path("matches.json"))
        self.scores = MatchScoreRepository(path("scores.json"))
        self.fees = FeeRepository(path("fees.json"))
        self.schedules = FeeScheduleRepository(path("fee_schedule.json"))
        self.reminders = ReminderRepository(path("reminders.json"))

        self.fee_service = FeeService(self.schedules, self.fees, self.members)
        self.booking_service = BookingService(self.bookings, self.courts)
        self.member_admin = MemberAdminService(
            self.members, self.fee_service, self.booking_service
        )
        self.team_service = TeamService(self.teams, self.members)
        self.court_service = CourtService(self.courts)
        self.match_service = MatchService(
            self.matches, self.team_service, self.courts, self.booking_service
        )
        self.score_service = ScoreService(
            self.scores,
            TennisScorer(),
            BadmintonScorer(),
            self.match_service,
            self.team_service,
        )
        # administrative services need a logged-in admin session
        self.as_admin()

    # -- session helpers ------------------------------------------------------
    def as_admin(self):
        auth_service.set_current_session(
            auth_service.create_session("bootstrap-admin", True, "Admin")
        )

    def as_member(self, member):
        auth_service.set_current_session(
            auth_service.create_session(
                member.id, bool(getattr(member, "adminFlag", False)), member.name
            )
        )

    def clear_session(self):
        auth_service.set_current_session(None)

    # -- convenience builders -------------------------------------------------
    def add_member(self, name, email, password="secret", admin=False):
        self.as_admin()
        return self.member_admin.createMember(name, email, password, admin)

    def add_court(self, court_id="c1", name="Court 1", sport="tennis"):
        self.as_admin()
        return self.courts.save(Court(name=name, sport=sport, id=court_id))

    def add_team(self, name="Team A", sport="tennis", player_ids=None, team_id=None):
        self.as_admin()
        team = self.team_service.saveTeam(name, sport, player_ids or [])
        return team

    def add_match(self, sport="tennis", court_id="c1", when=None):
        team_a = self.add_team(name="Home " + sport, sport=sport)
        team_b = self.add_team(name="Away " + sport, sport=sport)
        self.as_admin()
        return self.match_service.scheduleMatch(
            ADMIN_ID, when or slot(1, 10), sport, team_a.id, team_b.id, court_id
        )


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def fresh_world(base_dir=None):
    """A brand new ``World`` in a unique sub-directory.

    Property-based tests call this for every generated example, so that no
    state can leak from one example into the next (fixtures are not reset
    between Hypothesis examples).
    """
    import tempfile
    import uuid

    if base_dir is None:
        base_dir = tempfile.mkdtemp()
    return World(Path(base_dir) / uuid.uuid4().hex)


def fresh_dir():
    """A brand new temporary directory for tests that only use repositories."""
    import tempfile

    return Path(tempfile.mkdtemp())


# -- assertion helpers -------------------------------------------------------

def assert_login_refused(auth, email, password):
    """A refused login either raises or returns a falsy value; no session."""
    result = None
    try:
        result = auth.login(email, password)
    except Exception:  # noqa: BLE001 - any refusal signal is acceptable
        result = None
    assert not result


def assert_booking_rejected(callable_obj, *args, **kwargs):
    """A rejected booking raises or returns None / a non-open booking."""
    try:
        result = callable_obj(*args, **kwargs)
    except Exception:  # noqa: BLE001
        return
    if result is None:
        return
    status = str(getattr(result, "status", "")).upper()
    assert status in {"REJECTED", "CANCELLED"}, (
        "booking should have been rejected, got %r" % (result,)
    )


def is_open(booking):
    status = str(getattr(booking, "status", "")).upper()
    return status in {"OPEN", "BOOKED", "ACTIVE", "CONFIRMED"}


def is_cancelled(booking):
    return str(getattr(booking, "status", "")).upper() in {"CANCELLED", "CANCELED"}


def status_of(obj):
    return str(getattr(obj, "status", "")).upper()


def parse_pair(value):
    """Best-effort decoding of a score field into a (left, right) int pair."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except Exception:  # noqa: BLE001
            numbers = re.findall(r"-?\d+", value)
            if len(numbers) >= 2:
                return (int(numbers[0]), int(numbers[1]))
            raise AssertionError("cannot parse score pair from %r" % (value,))
    if isinstance(value, dict):
        lowered = {str(k).lower(): v for k, v in value.items()}
        for left, right in (
            ("a", "b"),
            ("home", "away"),
            ("sidea", "sideb"),
            ("first", "second"),
        ):
            if left in lowered and right in lowered:
                return (int(lowered[left]), int(lowered[right]))
        values = list(lowered.values())
        if len(values) == 2:
            return (int(values[0]), int(values[1]))
    if isinstance(value, (list, tuple)):
        if len(value) == 2 and all(
            not isinstance(x, (list, tuple, dict)) for x in value
        ):
            return (int(value[0]), int(value[1]))
        if value:
            return parse_pair(value[-1])
    raise AssertionError("cannot parse score pair from %r" % (value,))
