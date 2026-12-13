import os
import re

from playwright.sync_api import Page, expect

BASE = os.environ["SYSTEM_BASE_URL"]

WIN_X_RE = re.compile(r"X.*(?:win|won)", re.IGNORECASE)
WIN_O_RE = re.compile(r"O.*(?:win|won)", re.IGNORECASE)
DRAW_RE = re.compile(r"draw", re.IGNORECASE)


def _squares(page: Page):
    return page.locator(".board .square")


def _indicator(page: Page):
    return page.locator(".indicator")


def _new_game(page: Page):
    return page.locator(".new-game")


def _board(page: Page):
    return [square.inner_text().strip() for square in _squares(page).all()]


def _click_sequence(page: Page, moves):
    squares = _squares(page)
    for index in moves:
        squares.nth(index).click()


def _score_text(page: Page) -> str:
    """The text that shows the running score, whatever element holds it."""
    for selector in (".score", ".scoreboard", ".scores", "[data-score]", "#score"):
        locator = page.locator(selector)
        try:
            if locator.count() > 0:
                return locator.first.inner_text()
        except Exception:  # pragma: no cover - defensive only
            continue
    return page.inner_text("body")


def _number(text: str, after: str, before: str):
    match = re.search(after, text, re.IGNORECASE)
    if match:
        return int(match.group(1))
    match = re.search(before, text, re.IGNORECASE)
    if match:
        return int(match.group(1))
    return None


def _score(page: Page):
    """(X wins, O wins, draws) as the page currently shows them."""
    text = _score_text(page)
    x_wins = _number(text, r"\bX\b[^\d\n]{0,25}?(\d+)", r"(\d+)[^\d\n]{0,25}?\bX\b")
    o_wins = _number(text, r"\bO\b[^\d\n]{0,25}?(\d+)", r"(\d+)[^\d\n]{0,25}?\bO\b")
    draws = _number(
        text,
        r"draws?[^\d\n]{0,25}?(\d+)",
        r"(\d+)[^\d\n]{0,25}?draws?",
    )
    return (x_wins, o_wins, draws)


def _assert_score(page: Page, expected, context: str):
    actual = _score(page)
    assert actual == expected, (
        f"score should be {expected} (X wins, O wins, draws) {context}, "
        f"but the page shows {actual}; score text is {_score_text(page)!r}"
    )


def test_browser_uc02_displayed_score_counts_wins_and_draws(page: Page):
    """Verifies: UC-02, REQ-008-AC1, REQ-008-AC2, REQ-008-AC3, REQ-008-AC4"""
    page.goto(BASE + "/")

    # REQ-008-AC1: a freshly loaded page shows 0 - 0 - 0.
    _assert_score(page, (0, 0, 0), "on a freshly loaded page")

    # REQ-008-AC2: X wins the top row, only the X count moves.
    _click_sequence(page, [0, 3, 1, 4, 2])
    expect(_indicator(page)).to_have_text(WIN_X_RE)
    _assert_score(page, (1, 0, 0), "after an X win")

    # The "new game" control keeps the running score.
    _new_game(page).click()
    expect(_indicator(page)).to_have_text("X's turn")
    assert _board(page) == [""] * 9, f"board should be cleared, got {_board(page)}"
    _assert_score(page, (1, 0, 0), "after a new game following an X win")

    # REQ-008-AC3: O wins the middle row, only the O count moves.
    _click_sequence(page, [0, 3, 1, 4, 8, 5])
    expect(_indicator(page)).to_have_text(WIN_O_RE)
    _assert_score(page, (1, 1, 0), "after an O win")

    _new_game(page).click()
    expect(_indicator(page)).to_have_text("X's turn")
    _assert_score(page, (1, 1, 0), "after a new game following an O win")

    # REQ-008-AC4: a full board with no line counts exactly one draw.
    _click_sequence(page, [0, 1, 2, 4, 3, 5, 7, 6, 8])
    expect(_indicator(page)).to_have_text(DRAW_RE)
    _assert_score(page, (1, 1, 1), "after a draw")

    _new_game(page).click()
    expect(_indicator(page)).to_have_text("X's turn")
    assert _board(page) == [""] * 9, f"board should be cleared, got {_board(page)}"
    _assert_score(page, (1, 1, 1), "after a new game following a draw")

    # REQ-008 / REQ-006-AC2: reloading the page starts the score at zero again.
    page.reload()
    expect(_indicator(page)).to_have_text("X's turn")
    _assert_score(page, (0, 0, 0), "after reloading the page")
