"""Implements: UC-10"""

from match_score import MatchScore

SIDES = ("HOME", "AWAY")


def _index(side: str) -> int:
    """Position of a side in a [home, away] pair."""
    return 0 if side == "HOME" else 1


class BadmintonScorer:
    """Implements: UC-10"""

    def _snapshot(self, score: MatchScore) -> dict:
        """Copies the current score state so undo can restore it exactly."""
        return {
            "points": list(score.points),
            "games": list(score.games),
            "finishedGames": [list(pair) for pair in score.finishedGames],
            "status": score.status,
            "winnerSide": score.winnerSide,
        }

    def addPoint(self, score: MatchScore, side: str) -> MatchScore:
        """Implements: UC-10, UC-11, REQ-014-AC1, REQ-014-AC2, REQ-014-AC3, REQ-015-AC1, REQ-012-AC1, REQ-016-AC3"""
        if score.status != "IN_PROGRESS":
            raise RuntimeError("the match is already finished")
        if side not in SIDES:
            raise ValueError("side is neither home nor away")
        score.history.append(self._snapshot(score))
        mine = _index(side)
        theirs = 1 - mine
        score.points[mine] += 1
        game_won = (
            score.points[mine] >= 21 and score.points[mine] - score.points[theirs] >= 2
        ) or score.points[mine] >= 30
        if game_won:
            score.finishedGames.append([score.points[0], score.points[1]])
            score.points = [0, 0]
        games_won = [0, 0]
        for pair in score.finishedGames:
            games_won[0 if pair[0] > pair[1] else 1] += 1
        if games_won[0] >= 2:
            score.status = "FINISHED"
            score.winnerSide = "HOME"
        elif games_won[1] >= 2:
            score.status = "FINISHED"
            score.winnerSide = "AWAY"
        return score

    def undo(self, score: MatchScore) -> MatchScore:
        """Implements: UC-10, REQ-012-AC2"""
        if not score.history:
            raise RuntimeError("there is no entry to undo")
        previous = score.history.pop()
        score.points = list(previous.get("points", [0, 0]))
        score.games = list(previous.get("games", [0, 0]))
        score.finishedGames = [list(pair) for pair in previous.get("finishedGames", [])]
        score.status = previous.get("status", "IN_PROGRESS")
        score.winnerSide = previous.get("winnerSide", "")
        return score
