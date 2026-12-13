"""Wires the components together and starts the web front end, the reminder and backup jobs."""

import os
import threading
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Optional

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from auth_controller import AuthController
from auth_service import (
    AuthService,
    get_current_session,
    get_session,
    hash_password,
    require_admin,
    reset_current_session,
    set_current_session,
)
from badminton_scorer import BadmintonScorer
from backup_controller import BackupController
from backup_job import BackupJob
from backup_service import BackupService
from booking_controller import BookingController
from booking_repository import BookingRepository
from booking_service import BookingService
from court_repository import CourtRepository
from court_service import CourtService
from fee_controller import FeeController
from fee_repository import FeeRepository
from fee_schedule_repository import FeeScheduleRepository
from fee_service import FeeService
from index_page import IndexPage
from match_admin_controller import MatchAdminController
from match_repository import MatchRepository
from match_score_repository import MatchScoreRepository
from match_service import MatchService
from member_admin_controller import MemberAdminController
from member_admin_service import MemberAdminService
from member_record import MemberRecord
from member_repository import MemberRepository
from reminder_controller import ReminderController
from reminder_job import ReminderJob
from reminder_repository import ReminderRepository
from reminder_service import ReminderService
from score_controller import ScoreController
from score_service import ScoreService
from scoreboard_controller import ScoreboardController
from scoreboard_poller import ScoreboardPoller
from team_court_controller import TeamCourtController
from team_repository import TeamRepository
from team_service import TeamService
from tennis_scorer import TennisScorer

# ---------------------------------------------------------------- repositories

memberRepository = MemberRepository("data/members.json")
teamRepository = TeamRepository("data/teams.json")
feeScheduleRepository = FeeScheduleRepository("data/fee_schedules.json")
feeRepository = FeeRepository("data/fee_records.json")
courtRepository = CourtRepository("data/courts.json")
bookingRepository = BookingRepository("data/bookings.json")
matchRepository = MatchRepository("data/matches.json")
matchScoreRepository = MatchScoreRepository("data/match_scores.json")
reminderRepository = ReminderRepository("data/reminders.json")

# -------------------------------------------------------------------- services

authService = AuthService(memberRepository)
feeService = FeeService(feeScheduleRepository, feeRepository, memberRepository)
bookingService = BookingService(bookingRepository, courtRepository)
teamService = TeamService(teamRepository, memberRepository)
memberAdminService = MemberAdminService(memberRepository, feeService, bookingService)
courtService = CourtService(courtRepository)
matchService = MatchService(matchRepository, teamService, courtRepository, bookingService)
scoreService = ScoreService(matchScoreRepository, TennisScorer(), BadmintonScorer(), matchService, teamService)
reminderService = ReminderService(feeService, reminderRepository)
backupService = BackupService("data", "backups")

# ----------------------------------------------------------------------- jobs

reminderJob = ReminderJob(reminderService, "02:00")
backupJob = BackupJob(backupService, "03:00")

# ---------------------------------------------------------------- controllers

authController = AuthController(authService)
memberAdminController = MemberAdminController(memberAdminService)
teamCourtController = TeamCourtController(teamService, courtService, memberAdminService)
bookingController = BookingController(bookingService)
matchAdminController = MatchAdminController(matchService)
scoreController = ScoreController(scoreService)
scoreboardController = ScoreboardController(scoreService)
indexPage = IndexPage(teamCourtController, matchAdminController, bookingController)
scoreboardPoller = ScoreboardPoller(scoreboardController, indexPage, 1500)
reminderController = ReminderController(reminderService)
feeController = FeeController(feeService)
backupController = BackupController(backupService)

app = FastAPI(title="Tennis and Badminton Club")

SRC_DIR = Path(__file__).resolve().parent
INDEX_PAGE = SRC_DIR / "index.html"
SESSION_COOKIE = "session"


# ------------------------------------------------------------------ sessions


@app.middleware("http")
async def sessionCookieMiddleware(request: Request, callNext):
    """Gives every request the session of its own cookie; without a valid cookie it is a visitor."""
    currentToken = set_current_session(get_session(request.cookies.get(SESSION_COOKIE)))
    try:
        return await callNext(request)
    finally:
        reset_current_session(currentToken)


# ------------------------------------------------------------ error translation


@app.exception_handler(PermissionError)
async def _permission_error(request: Request, exc: PermissionError) -> JSONResponse:
    return JSONResponse({"error": str(exc)}, status_code=403)


@app.exception_handler(LookupError)
async def _lookup_error(request: Request, exc: LookupError) -> JSONResponse:
    return JSONResponse({"error": str(exc)}, status_code=404)


@app.exception_handler(FileNotFoundError)
async def _missing_file(request: Request, exc: FileNotFoundError) -> JSONResponse:
    return JSONResponse({"error": str(exc)}, status_code=404)


@app.exception_handler(ValueError)
async def _value_error(request: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse({"error": str(exc)}, status_code=400)


@app.exception_handler(RuntimeError)
async def _runtime_error(request: Request, exc: RuntimeError) -> JSONResponse:
    return JSONResponse({"error": str(exc)}, status_code=409)


# -------------------------------------------------------------------- helpers


def _requireAdminPage() -> None:
    """Guards an admin page: a visitor is told to log in, a normal member is denied."""
    if get_current_session() is None:
        raise HTTPException(status_code=401, detail="not logged in")
    require_admin()


def _parseDateTime(value) -> Optional[datetime]:
    """Parses an ISO date and time coming from the web front end."""
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        raise ValueError("start is not a valid slot time")


# ----------------------------------------------------------- login and password


def _index_page() -> HTMLResponse:
    """Serves the one web front end page; the design's html endpoints return this page."""
    return HTMLResponse(indexPage.render())


@app.get("/")
def get_app_page() -> HTMLResponse:
    """Serves the one web front end at the root so every function is reachable there (REQ-022-AC2)."""
    return _index_page()


@app.get("/login")
def get_login() -> HTMLResponse:
    return _index_page()


@app.post("/login")
def post_login(payload: dict = Body(...)) -> JSONResponse:
    session = authController.login(payload.get("email", ""), payload.get("password", ""))
    body = {
        "memberId": session["memberId"],
        "name": session.get("name", ""),
        "adminFlag": session["adminFlag"],
    }
    response = JSONResponse(body)
    response.set_cookie(
        SESSION_COOKIE,
        session["token"],
        httponly=True,
        samesite="lax",
        path="/",
        max_age=8 * 3600,
    )
    return response


@app.get("/password")
def get_password() -> HTMLResponse:
    return _index_page()


@app.post("/password")
def post_password(payload: dict = Body(...)) -> dict:
    return {"changed": authController.changePassword(payload.get("newPassword", ""))}


# -------------------------------------------------------------------- members


@app.get("/members")
def list_members() -> list:
    return memberAdminController.listMembers()


@app.get("/members/new")
def get_create_member_form() -> dict:
    _requireAdminPage()
    return {"page": "member-new"}


@app.get("/members/{memberId}/edit")
def get_edit_member_form(memberId: str) -> dict:
    _requireAdminPage()
    return {"page": "member-edit", "memberId": memberId}


@app.post("/members")
def create_member(payload: dict = Body(...)) -> dict:
    return memberAdminController.createMember(
        payload.get("name", ""),
        payload.get("email", ""),
        payload.get("initialPassword", ""),
        bool(payload.get("adminFlag", False)),
    )


@app.post("/members/{memberId}")
def update_member(memberId: str, payload: dict = Body(...)) -> dict:
    return memberAdminController.updateMember(
        memberId,
        payload.get("name", ""),
        payload.get("email", ""),
        bool(payload.get("adminFlag", False)),
    )


@app.post("/members/{memberId}/admin")
def set_admin_flag(memberId: str, payload: dict = Body(...)) -> dict:
    return {"changed": memberAdminController.setAdminFlag(memberId, bool(payload.get("adminFlag", False)))}


@app.post("/members/{memberId}/delete")
def delete_member(memberId: str) -> dict:
    return {"deleted": memberAdminController.deleteMember(memberId)}


# ------------------------------------------------------------- teams and courts


@app.get("/teams/new")
def get_team_form() -> dict:
    _requireAdminPage()
    return {"page": "team-new"}


@app.post("/teams")
def save_team(payload: dict = Body(...)) -> dict:
    return teamCourtController.saveTeam(
        payload.get("name", ""),
        payload.get("sport", ""),
        list(payload.get("playerIds", [])),
    )


@app.get("/courts/new")
def get_court_form() -> dict:
    _requireAdminPage()
    return {"page": "court-new"}


@app.post("/courts")
def save_court(payload: dict = Body(...)) -> dict:
    return teamCourtController.saveCourt(payload.get("name", ""), payload.get("sport", ""))


@app.get("/api/courts")
def list_courts() -> list:
    """Read-only court list for the court picker and the admin court list (REQ-006-AC1, REQ-022-AC2)."""
    return teamCourtController.listCourts()


@app.get("/api/teams")
def list_teams() -> list:
    """Read-only team list for the team lists and team names (REQ-005-AC1, REQ-022-AC2)."""
    return teamCourtController.listTeams()


# ------------------------------------------------------------------- bookings


@app.get("/bookings/new")
def get_booking_form() -> dict:
    return {"page": "booking-new"}


@app.post("/bookings")
def book_court(payload: dict = Body(...)) -> dict:
    return bookingController.bookCourt(payload.get("courtId", ""), _parseDateTime(payload.get("start")))


@app.post("/bookings/{bookingId}/cancel")
def cancel_booking(bookingId: str) -> dict:
    return {"cancelled": bookingController.cancelBooking(bookingId)}


@app.get("/api/bookings/mine")
def list_my_bookings() -> list:
    """The logged-in member's own open bookings, for My bookings (REQ-028-AC1, REQ-028-AC3)."""
    return bookingController.listMyBookings()


@app.get("/matches/{matchId}/booking")
def get_match_booking_form(matchId: str) -> dict:
    return {"page": "match-booking", "matchId": matchId}


@app.post("/matches/{matchId}/booking")
def book_court_for_match(matchId: str, payload: dict = Body(...)) -> dict:
    return bookingController.bookCourtForMatch(
        payload.get("courtId", ""), _parseDateTime(payload.get("start")), matchId
    )


# --------------------------------------------------------------------- matches


@app.get("/matches/new")
def get_match_form() -> dict:
    _requireAdminPage()
    return {"page": "match-new"}


@app.get("/api/matches")
def list_matches() -> list:
    """Read-only match list with team names, sport and status (REQ-011-AC1, REQ-022-AC2)."""
    return matchAdminController.listMatches()


@app.post("/matches")
def schedule_match(payload: dict = Body(...)) -> dict:
    return matchAdminController.scheduleMatch(
        (get_current_session() or {}).get("memberId", ""),
        _parseDateTime(payload.get("dateTime")),
        payload.get("sport", ""),
        payload.get("homeTeamId", ""),
        payload.get("awayTeamId", ""),
        payload.get("courtId", ""),
    )


@app.post("/matches/{matchId}/start")
def start_match(matchId: str) -> dict:
    return scoreController.startMatch(matchId)


@app.post("/matches/{matchId}/points")
def enter_point(matchId: str, payload: dict = Body(...)) -> dict:
    return scoreController.enterPoint(matchId, payload.get("side", ""))


@app.post("/matches/{matchId}/undo")
def undo_last_entry(matchId: str) -> dict:
    return scoreController.undoLastEntry(matchId)


@app.post("/matches/{matchId}/result")
def correct_result(matchId: str, payload: dict = Body(...)) -> dict:
    return scoreController.correctResult(matchId, payload.get("correctedResult", {}))


# ------------------------------------------------------------------ scoreboard


@app.get("/api/scoreboard")
def get_scoreboard() -> dict:
    return scoreboardController.getScoreboard()


@app.get("/scoreboard")
def get_scoreboard_page() -> HTMLResponse:
    scoreboardPoller.poll()
    return _index_page()


# ------------------------------------------------------------------------ fees


@app.get("/fees/schedule")
def get_fee_schedule() -> dict:
    _requireAdminPage()
    return {"page": "fee-schedule"}


@app.post("/fees/schedule")
def set_yearly_fee(payload: dict = Body(...)) -> dict:
    return feeController.setYearlyFee(int(payload.get("year", 0)), Decimal(str(payload.get("amount", "0"))))


@app.get("/fees/{memberId}/{year}")
def get_fee_record(memberId: str, year: int) -> dict:
    return feeController.getFeeRecord(memberId, year)


@app.post("/fees/{memberId}/{year}/paid")
def mark_fee_paid(memberId: str, year: int) -> dict:
    return feeController.markPaid(memberId, year)


# ------------------------------------------------------------------- reminders


@app.get("/reminders")
def get_reminders() -> list:
    return reminderController.getReminders()


# ---------------------------------------------------------------------- backup


@app.get("/backup")
def get_backup() -> dict:
    _requireAdminPage()
    return {"page": "backup"}


@app.post("/backup/restore")
def restore_backup(payload: dict = Body(...)) -> dict:
    return {"restored": backupController.restore(payload.get("backupPath", ""))}


# ------------------------------------------------------------------------ jobs


def _runDaily(job, hour: int) -> None:
    """Runs a scheduled job once per day at the given hour."""
    while True:
        now = datetime.now()
        seconds = ((hour - now.hour - 1) % 24) * 3600 + (60 - now.minute) * 60 + 60
        time.sleep(max(seconds, 60))
        job.runDaily()


def _startJobs() -> None:
    try:
        threading.Thread(target=_runDaily, args=(reminderJob, 2), daemon=True).start()
        threading.Thread(target=_runDaily, args=(backupJob, 3), daemon=True).start()
    except Exception:  # pragma: no cover - the jobs are optional at start up
        pass


# ------------------------------------------------------------ first start admin


def _seedAdminMember() -> None:
    """Creates the first admin member from ADMIN_EMAIL and ADMIN_PASSWORD on a fresh install.

    Only admins may create members, so without this nobody could ever log in. Nothing is
    created when the two environment variables are not set or when members already exist.
    """
    email = (os.environ.get("ADMIN_EMAIL") or "").strip()
    password = os.environ.get("ADMIN_PASSWORD") or ""
    if not email or not password:
        return
    if memberRepository.findAll():
        return
    member = MemberRecord(
        name="Board admin",
        email=email,
        password=hash_password(password),
        adminFlag=True,
        feeStatus="open",
    )
    member = memberRepository.save(member)
    feeService.ensureFeeRecord(member.id, date.today().year)


_startJobs()
_seedAdminMember()
