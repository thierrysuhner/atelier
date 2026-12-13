"""Implements: UC-10, UC-11"""

from auth_service import require_admin
from badminton_scorer import BadmintonScorer
from match_score import MatchScore
from match_score_repository import MatchScoreRepository, _pair, _pairs
from match_service import MatchService
from team_service import TeamService
from tennis_scorer import TennisScorer

SIDES = ("HOME", "AWAY")


def _score_to_dict(score: MatchScore) -> dict:
    """Builds the plain score answer; finished sets/games stay [home, away] pairs."""
    return {
        "matchId": score.matchId,
        "sport": score.sport,
        "status": score.status,
        "winnerSide": score.winnerSide,
        "points": list(score.points),
        "games": list(score.games),
        "finishedSets": [list(pair) for pair in score.finishedSets],
        "finishedGames": [list(pair) for pair in score.finishedGames],
    }


def _corrected_pair(value) -> list:
    """A [home, away] pair from a corrected result; anything else is refused."""
    pair = _pair(value, (None, None))
    if None in pair:
        raise ValueError("the corrected result is not valid for the sport")
    return pair


class ScoreService:
    """Implements: UC-10, UC-11"""

    def __init__(
        self,
        matchScoreRepository: MatchScoreRepository,
        tennisScorer: TennisScorer,
        badmintonScorer: BadmintonScorer,
        matchService: MatchService,
        teamService: TeamService,
    ) -> None:
        self._scores = matchScoreRepository
        self._tennis = tennisScorer
        self._badminton = badmintonScorer
        self._matches = matchService
        self._teams = teamService

    def _scorerFor(self, sport: str):
        """Picks the scorer of the match sport."""
        return self._badminton if sport == "badminton" else self._tennis

    def startMatch(self, matchId: str) -> MatchScore:
        """Implements: UC-10, UC-11, UC-01, SC-11, REQ-012-AC1, REQ-012-AC3, REQ-016-AC1, REQ-015-AC1, REQ-002-AC1"""
        require_admin()
        match = self._matches.getMatch(matchId)
        if match is None:
            raise LookupError("the match doesn't exist")
        if self._scores.findById(matchId) is not None:
            raise RuntimeError("the match is already in progress or finished")
        score = MatchScore(
            matchId=matchId,
            sport=match.sport,
            status="IN_PROGRESS",
            winnerSide="",
            points=[0, 0],
            games=[0, 0],
            finishedSets=[],
            finishedGames=[],
            history=[],
        )
        self._scores.save(score)
        self._matches.updateMatchStatus(matchId, "IN_PROGRESS")
        return score

    def enterPoint(self, matchId: str, side: str) -> MatchScore:
        """Implements: UC-10, UC-01, UC-11, SC-11, REQ-012-AC1, REQ-012-AC3, REQ-013-AC1, REQ-013-AC2, REQ-013-AC3, REQ-014-AC1, REQ-014-AC2, REQ-014-AC3, REQ-015-AC1, REQ-002-AC1"""
        require_admin()
        if side not in SIDES:
            raise ValueError("side is neither home nor away")
        score = self._scores.findById(matchId)
        if score is None:
            self.startMatch(matchId)
            score = self._scores.findById(matchId)
        if score.status != "IN_PROGRESS":
            raise RuntimeError("the match is not in progress")
        scorer = self._scorerFor(score.sport)
        score = scorer.addPoint(score, side)
        self._scores.save(score)
        self._matches.updateMatchStatus(matchId, score.status)
        return score

    def undoLastEntry(self, matchId: str) -> MatchScore:
        """Implements: UC-10, SC-12, REQ-012-AC2, REQ-012-AC3"""
        require_admin()
        score = self._scores.findById(matchId)
        if score is None:
            raise LookupError("the match doesn't exist")
        scorer = self._scorerFor(score.sport)
        score = scorer.undo(score)
        self._scores.save(score)
        self._matches.updateMatchStatus(matchId, score.status)
        return score

    def correctResult(self, matchId: str, correctedResult: dict) -> MatchScore:
        """Implements: UC-10, SC-12, REQ-015-AC2, REQ-012-AC3"""
        require_admin()
        score = self._scores.findById(matchId)
        if score is None:
            raise LookupError("the match doesn't exist")
        if score.status != "FINISHED":
            raise RuntimeError("the match is not finished")
        correctedResult = correctedResult or {}
        winner = correctedResult.get("winnerSide", score.winnerSide)
        if winner not in ("HOME", "AWAY", ""):
            raise ValueError("the corrected result is not valid for the sport")
        score.winnerSide = winner
        if "points" in correctedResult:
            score.points = _corrected_pair(correctedResult.get("points"))
        if "games" in correctedResult:
            score.games = _corrected_pair(correctedResult.get("games"))
        if "finishedSets" in correctedResult:
            score.finishedSets = _pairs(correctedResult.get("finishedSets"))
        if "finishedGames" in correctedResult:
            score.finishedGames = _pairs(correctedResult.get("finishedGames"))
        score.status = "FINISHED"
        self._scores.save(score)
        return score

    def getScoreboard(self) -> dict:
        """Implements: UC-11, UC-06, UC-01, SC-13, REQ-016-AC1, REQ-016-AC2, REQ-016-AC3, REQ-021-AC2, REQ-002-AC3"""
        # One read of the matches and the team names per poll, not one per score
        # (REQ-021-AC2: 200 viewers polling).
        matches = self._matches.matchesById()
        names = self._teams.teamNames()
        live = [self._scoreboardEntry(score, matches, names) for score in self._scores.findLive()]
        finished = [
            self._scoreboardEntry(score, matches, names) for score in self._scores.findFinished()
        ]
        return {"live": live, "finished": finished}

    def _scoreboardEntry(self, score: MatchScore, matches: dict, names: dict) -> dict:
        """Builds one scoreboard entry with the team names and the winning team's name."""
        entry = _score_to_dict(score)
        match = matches.get(score.matchId)
        entry["homeTeamName"] = names.get(match.homeTeamId, "") if match is not None else ""
        entry["awayTeamName"] = names.get(match.awayTeamId, "") if match is not None else ""
        if score.status == "FINISHED" and score.winnerSide == "HOME":
            entry["winnerTeamName"] = entry["homeTeamName"]
        elif score.status == "FINISHED" and score.winnerSide == "AWAY":
            entry["winnerTeamName"] = entry["awayTeamName"]
        else:
            entry["winnerTeamName"] = ""
        return entry
