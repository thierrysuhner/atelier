"""Persistence, daily backup/restore, service split and capacity
(REQ-019, REQ-020, REQ-021, REQ-022) - scenario SC-17."""

import importlib
import os
from datetime import date
from decimal import Decimal

import pytest

from backup_controller import BackupController
from backup_job import BackupJob
from backup_service import BackupService
from booking_repository import BookingRepository
from court_repository import CourtRepository
from fee_repository import FeeRepository
from match_repository import MatchRepository
from match_score_repository import MatchScoreRepository
from member_repository import MemberRepository
from member_record import MemberRecord
from reminder_repository import ReminderRepository
from team_repository import TeamRepository

from conftest import ADMIN_ID, is_open, slot

# the score service names the two sides "HOME" and "AWAY"
HOME = "HOME"


YEAR = 2024


def test_uc14_all_stored_data_survives_a_restart(tmp_path):
    """Verifies: REQ-019-AC1"""
    from conftest import World

    world = World(tmp_path)
    member = world.add_member("Alice", "alice@club.test")
    world.add_court()
    world.as_member(member)
    booking = world.booking_service.bookCourt(member.id, "c1", slot(1, 10))
    world.as_admin()
    team = world.team_service.saveTeam("Tennis A", "tennis", [member.id])
    other_team = world.team_service.saveTeam("Tennis B", "tennis", [])
    match = world.match_service.scheduleMatch(
        ADMIN_ID, slot(2, 10), "tennis", team.id, other_team.id, "c1"
    )
    world.score_service.startMatch(match.id)
    world.score_service.enterPoint(match.id, HOME)
    world.fee_service.setYearlyFee(YEAR, Decimal("99.00"))
    world.fee_service.ensureFeeRecord(member.id, YEAR)
    world.fee_service.markPaid(member.id, YEAR)
    # a second member whose fee stays open, so that the reminder job has work
    debtor = world.members.save(
        MemberRecord(
            name="Debtor",
            email="debtor@club.test",
            password="x",
            adminFlag=False,
            feeStatus="open",
        )
    )
    world.fee_service.ensureFeeRecord(debtor.id, YEAR)
    from reminder_service import ReminderService
    ReminderService(world.fee_service, world.reminders).createOverdueReminders(
        date(2024, 6, 1)
    )

    # "restart": brand new repository objects on the very same directory
    members = MemberRepository(str(tmp_path / "members.json"))
    teams = TeamRepository(str(tmp_path / "teams.json"))
    courts = CourtRepository(str(tmp_path / "courts.json"))
    bookings = BookingRepository(str(tmp_path / "bookings.json"))
    matches = MatchRepository(str(tmp_path / "matches.json"))
    scores = MatchScoreRepository(str(tmp_path / "scores.json"))
    fees = FeeRepository(str(tmp_path / "fees.json"))
    reminders = ReminderRepository(str(tmp_path / "reminders.json"))

    assert members.findById(member.id) is not None
    assert members.findById(member.id).email == "alice@club.test"
    assert teams.findById(team.id) is not None
    assert courts.findById("c1") is not None
    assert bookings.findById(booking.id) is not None
    assert matches.findById(match.id) is not None
    assert scores.findById(match.id) is not None
    assert fees.findByMemberAndYear(member.id, YEAR) is not None
    assert fees.findByMemberAndYear(member.id, YEAR).paid is True
    assert members.findById(debtor.id) is not None
    assert fees.findByMemberAndYear(debtor.id, YEAR).paid is False
    assert reminders.existsForMemberAndYear(debtor.id, YEAR) is True


def test_uc14_daily_backup_is_created(tmp_path):
    """Verifies: REQ-020-AC1, SC-17"""
    from conftest import World

    world = World(tmp_path / "data")
    world.add_member("Alice", "alice@club.test")
    backup_dir = tmp_path / "backups"
    service = BackupService(str(tmp_path / "data"), str(backup_dir))
    job = BackupJob(service, "02:00")

    path = job.runDaily()

    assert path
    assert os.path.exists(path)
    assert len(os.listdir(str(backup_dir))) == 1


def test_uc14_only_one_backup_per_day(tmp_path):
    """Verifies: REQ-020-AC1"""
    from conftest import World

    World(tmp_path / "data").add_member("Alice", "alice@club.test")
    backup_dir = tmp_path / "backups"
    service = BackupService(str(tmp_path / "data"), str(backup_dir))

    service.createDailyBackup()
    service.createDailyBackup()

    assert len(os.listdir(str(backup_dir))) == 1


def test_uc14_data_is_restored_from_backup(tmp_path):
    """Verifies: REQ-020-AC2, SC-17"""
    from conftest import World

    world = World(tmp_path / "data")
    alice = world.add_member("Alice", "alice@club.test")
    backup_dir = tmp_path / "backups"
    service = BackupService(str(tmp_path / "data"), str(backup_dir))
    path = service.createDailyBackup()

    # lose Alice after the backup was taken
    world.members.delete(alice.id)
    assert MemberRepository(str(tmp_path / "data" / "members.json")).findById(alice.id) is None

    controller = BackupController(service)
    assert controller.restore(path) is True

    restored = MemberRepository(str(tmp_path / "data" / "members.json"))
    assert restored.findById(alice.id) is not None


# -- REQ-022: service split --------------------------------------------------

@pytest.mark.parametrize(
    "module_name",
    [
        "member_admin_service",
        "booking_service",
        "score_service",
        "reminder_job",
        "main",
    ],
)
def test_uc14_required_services_are_present(module_name):
    """Verifies: REQ-022-AC1"""
    module = importlib.import_module(module_name)
    assert module is not None


def test_uc14_all_functions_reachable_through_one_web_front_end():
    """Verifies: REQ-022-AC1, REQ-022-AC2"""
    import main

    for handler in [
        "get_login",
        "post_login",
        "list_members",
        "create_member",
        "book_court",
        "cancel_booking",
        "schedule_match",
        "enter_point",
        "get_scoreboard",
        "set_yearly_fee",
        "get_reminders",
        "restore_backup",
        # the controls of the one app page: club matches, fees and backups
        "get_booking_form",
        "save_team",
        "save_court",
        "start_match",
        "undo_last_entry",
        "correct_result",
        "mark_fee_paid",
        "get_backup",
    ]:
        assert callable(getattr(main, handler, None)), handler

    paths = {getattr(route, "path", "") for route in main.app.routes}
    for expected in [
        "/",
        "/login",
        "/members",
        "/teams",
        "/courts",
        "/bookings",
        "/matches",
        "/api/scoreboard",
        "/scoreboard",
        "/fees/schedule",
        "/reminders",
        "/backup",
        "/backup/restore",
    ]:
        assert expected in paths, expected


# -- REQ-021: capacity ------------------------------------------------------

def test_uc06_system_operates_at_club_size_load(tmp_path):
    """Verifies: REQ-021-AC1"""
    from conftest import World

    world = World(tmp_path)
    for i in range(8):
        world.add_court(court_id="c%d" % i, name="Court %d" % i,
                        sport="tennis" if i % 2 == 0 else "badminton")
    members = []
    for i in range(300):
        members.append(world.members.save(
            MemberRecord(
                name="Member %d" % i,
                email="m%d@club.test" % i,
                password="x",
                adminFlag=False,
                feeStatus="open",
            )
        ))
    for i in range(15):
        sport = "tennis" if i % 2 == 0 else "badminton"
        world.team_service.saveTeam("Team %d" % i, sport, [])

    created = 0
    for i in range(60):
        court_id = "c%d" % (i % 8)
        hour = 8 + (i // 8)
        world.as_member(members[i])
        booking = world.booking_service.bookCourt(
            members[i].id, court_id, slot(1, hour)
        )
        if is_open(booking):
            created += 1

    assert created == 60
    world.as_admin()
    assert len(world.member_admin.listMembers()) == 300
    assert len(world.teams.findAll()) == 15
    # administrative editing still works
    world.member_admin.updateMember(members[0].id, "Renamed", "renamed@club.test", False)
    assert world.members.findById(members[0].id).name == "Renamed"


def test_uc11_scoreboard_updates_under_five_matches_and_many_viewers(tmp_path):
    """Verifies: REQ-021-AC2"""
    import time

    from conftest import World

    world = World(tmp_path)
    matches = []
    for i in range(5):
        court_id = "c%d" % i
        world.add_court(court_id=court_id, name="Court %d" % i, sport="tennis")
        home = world.team_service.saveTeam("Home %d" % i, "tennis", [])
        away = world.team_service.saveTeam("Away %d" % i, "tennis", [])
        match = world.match_service.scheduleMatch(
            ADMIN_ID, slot(1, 10 + i), "tennis", home.id, away.id, court_id
        )
        world.score_service.startMatch(match.id)
        world.score_service.enterPoint(match.id, HOME)
        matches.append(match)

    started = time.time()
    for _ in range(200):
        payload = world.score_service.getScoreboard()
    elapsed = time.time() - started

    assert payload is not None
    # 200 viewer polls must stay comfortably inside the 2 second update budget
    assert elapsed < 2.0
