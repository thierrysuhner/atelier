"""Implements: UC-11"""

from index_page import IndexPage
from scoreboard_controller import ScoreboardController


class ScoreboardPoller:
    """Implements: UC-11"""

    def __init__(
        self,
        scoreboardController: ScoreboardController,
        indexPage: IndexPage,
        intervalMs: int = 1500,
    ) -> None:
        self.intervalMs = intervalMs
        self._controller = scoreboardController
        self._page = indexPage
        self._last = {"live": [], "finished": []}

    def poll(self) -> dict:
        """Implements: UC-11, UC-06, SC-13, REQ-016-AC1, REQ-016-AC2, REQ-016-AC3, REQ-016-AC4, REQ-021-AC2"""
        try:
            self._last = self._render(self._controller.getScoreboard())
        except Exception:
            # a failed poll keeps the last shown score and is retried on the next tick
            pass
        return self._last

    def _render(self, view: dict) -> dict:
        """Re-renders every entry through IndexPage.formatScore as plain text (REQ-016-AC4)."""
        view = view or {}
        rendered = {}
        for key in ("live", "finished"):
            rendered[key] = [
                {**entry, "scoreText": self._page.formatScore(entry)}
                for entry in view.get(key, [])
            ]
        return rendered
