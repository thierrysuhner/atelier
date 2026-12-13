"""Implements: UC-01, UC-02, UC-03, UC-04, UC-05, UC-06, UC-07, UC-08, UC-09, UC-10, UC-11, UC-12, UC-13, UC-14"""

import json
from pathlib import Path

from auth_service import get_current_session
from booking_controller import BookingController
from match_admin_controller import MatchAdminController
from team_court_controller import TeamCourtController

TENNIS_POINTS = ("0", "15", "30", "40")


def _pair(value) -> list:
    """Reads a score value as a [home, away] pair; anything missing reads as 0:0."""
    if isinstance(value, dict):
        return [int(value.get("HOME", 0)), int(value.get("AWAY", 0))]
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        return [int(value[0]), int(value[1])]
    return [0, 0]


def _pairs(value) -> list:
    """Reads the finished sets/games as [home, away] pairs; empty or missing gives no pair."""
    if not isinstance(value, (list, tuple)):
        return []
    pairs = []
    for entry in value:
        if isinstance(entry, (list, tuple)) and len(entry) >= 2:
            pairs.append([int(entry[0]), int(entry[1])])
    return pairs


def _plain_text(value) -> str:
    """A server-supplied value as plain text: markup characters are escaped (REQ-016-AC4)."""
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#x27;")
    )


def _tennis_point(value: int, other: int) -> str:
    """Renders a raw tennis point count as 0/15/30/40/Ad."""
    if value >= 4:
        return "Ad" if value > other else "40"
    return TENNIS_POINTS[max(value, 0)]


class IndexPage:
    """Implements: UC-01, UC-02, UC-03, UC-04, UC-05, UC-06, UC-07, UC-08, UC-09, UC-10, UC-11, UC-12, UC-13, UC-14"""

    def __init__(
        self,
        teamCourtController: TeamCourtController,
        matchAdminController: MatchAdminController,
        bookingController: BookingController,
        pagePath: str = "",
    ) -> None:
        self.sections = [
            "login",
            "members",
            "teams",
            "courts",
            "club-matches",
            "book-a-court",
            "my-bookings",
            "mark-fee-paid",
            "backups",
            "scoreboard",
        ]
        self.pollIntervalMs = 1000
        self._teamCourt = teamCourtController
        self._matches = matchAdminController
        self._bookings = bookingController
        self._pagePath = pagePath or str(Path(__file__).resolve().parent / "index.html")

    def render(self) -> str:
        """Implements: UC-01, UC-06, UC-11, UC-07, UC-02, UC-10, UC-04, UC-09, REQ-022-AC2, REQ-016-AC1, REQ-016-AC3, REQ-016-AC4, REQ-028-AC1, REQ-028-AC2, REQ-004-AC2, REQ-027-AC2, REQ-015-AC2, REQ-005-AC1, REQ-011-AC1, REQ-002-AC1, REQ-002-AC3"""
        html = Path(self._pagePath).read_text(encoding="utf-8")
        courts = self._teamCourt.listCourts()
        teams = self._teamCourt.listTeams()
        matches = self._matches.listMatches()
        bootstrap = {
            "courts": courts,
            "teams": teams,
            "matches": matches,
            "session": self._sessionInfo(),
            "myBookings": self._myBookings(),
            "pollIntervalMs": self.pollIntervalMs,
        }
        script = (
            "<script>window.__bootstrap = "
            + json.dumps(bootstrap).replace("<", "\\u003c")
            + ";</script>\n</head>"
        )
        return html.replace("</head>", script)

    def _sessionInfo(self) -> dict:
        """The session of this request for the page, or None for a visitor."""
        session = get_current_session()
        if session is None:
            return None
        return {
            "memberId": session.get("memberId", ""),
            "name": session.get("name", ""),
            "adminFlag": bool(session.get("adminFlag")),
        }

    def _myBookings(self) -> list:
        """The logged-in member's own open bookings for the page; a visitor gets none."""
        if get_current_session() is None:
            return []
        try:
            return self._bookings.listMyBookings()
        except PermissionError:
            return []

    def formatScore(self, score: dict) -> str:
        """Implements: UC-11, SC-13, REQ-016-AC1, REQ-016-AC3, REQ-016-AC4"""
        score = score or {}
        sport = score.get("sport", "")
        parts = []
        for pair in _pairs(score.get("finishedSets")) + _pairs(score.get("finishedGames")):
            parts.append(str(pair[0]) + ":" + str(pair[1]))
        if score.get("status") == "FINISHED":
            winner = score.get("winnerTeamName") or score.get("winnerSide") or ""
            if winner:
                parts.append("winner " + _plain_text(winner))
            return " ".join(parts)
        points = _pair(score.get("points"))
        if sport == "badminton":
            parts.append("points " + str(points[0]) + ":" + str(points[1]))
        else:
            games = _pair(score.get("games"))
            parts.append("games " + str(games[0]) + ":" + str(games[1]))
            if games[0] >= 6 and games[1] >= 6:
                # a tiebreak counts its points 1, 2, 3, ... (REQ-013), not 15/30/40
                parts.append("tiebreak " + str(points[0]) + ":" + str(points[1]))
            else:
                parts.append(
                    "points "
                    + _tennis_point(points[0], points[1])
                    + ":"
                    + _tennis_point(points[1], points[0])
                )
        return " ".join(parts)
