import os
import re

from playwright.sync_api import Page, expect

BASE = os.environ["SYSTEM_BASE_URL"]

WIN_RE = re.compile(r"X.*(?:win|won)", re.IGNORECASE)
RESULT_RE = re.compile(r"win|won|draw", re.IGNORECASE)


def _squares(page: Page):
    return page.locator(".board .square")


def _indicator(page: Page):
    return page.locator(".indicator")


def _new_game(page: Page):
    return page.locator(".new-game")


def _board(page: Page):
    return [s.inner_text().strip() for s in _squares(page).all()]


def _indicator_text(page: Page):
    return _indicator(page).inner_text().strip()


def _highlighted(page: Page):
    return [
        i
        for i, square in enumerate(_squares(page).all())
        if "highlight" in (square.get_attribute("class") or "")
    ]


def _click_sequence(page: Page, moves):
    squares = _squares(page)
    for index in moves:
        squares.nth(index).click()


def _assert_empty_fresh_board(page: Page):
    """REQ-005-AC1/AC2: empty board, no highlight, X to move."""
    expect(_indicator(page)).to_have_text("X's turn")
    board = _board(page)
    assert board == [""] * 9, f"board should be cleared, got {board}"
    marked = _highlighted(page)
    assert marked == [], f"no square may stay highlighted, highlighted: {marked}"
    assert _indicator_text(page) == "X's turn"


def test_browser_uc03_new_game_after_finished_game(page: Page):
    """Verifies: UC-03, REQ-005-AC1, REQ-005-AC3, REQ-006-AC1"""
    page.goto(BASE + "/")

    expect(_new_game(page)).to_be_visible()
    assert _new_game(page).is_visible(), "new game control must be available"

    # X wins with the top row.
    _click_sequence(page, [0, 3, 1, 4, 2])
    expect(_indicator(page)).to_have_text(WIN_RE)
    result_text = _indicator_text(page)
    assert WIN_RE.search(result_text), f"game should have ended with an X win, got {result_text!r}"
    assert _board(page)[:3] == ["X", "X", "X"], f"winning line missing: {_board(page)}"

    # REQ-005-AC3: the control is still there in a finished game.
    expect(_new_game(page)).to_be_visible()
    assert _new_game(page).is_visible(), "new game control must be available after the game ended"

    _new_game(page).click()

    # REQ-005-AC1: board cleared and X starts.
    _assert_empty_fresh_board(page)
    expect(_new_game(page)).to_be_visible()
    assert _new_game(page).is_visible(), "new game control must still be available"

    # REQ-006-AC1: nothing from the finished game is shown.
    text = _indicator_text(page)
    assert not RESULT_RE.search(text), f"previous result must not be shown, indicator is {text!r}"


def test_browser_uc03_new_game_during_play(page: Page):
    """Verifies: UC-03, REQ-005-AC2, REQ-005-AC3"""
    page.goto(BASE + "/")

    squares = _squares(page)
    squares.nth(0).click()
    squares.nth(4).click()
    expect(squares.nth(0)).to_have_text("X")
    expect(squares.nth(4)).to_have_text("O")
    expect(_indicator(page)).to_have_text("X's turn")
    assert _indicator_text(page) == "X's turn"

    # REQ-005-AC3: the control is available while the game is in progress.
    expect(_new_game(page)).to_be_visible()
    assert _new_game(page).is_visible(), "new game control must be available during play"

    _new_game(page).click()

    # REQ-005-AC2: board cleared immediately and X starts.
    _assert_empty_fresh_board(page)
    expect(_new_game(page)).to_be_visible()
    assert _new_game(page).is_visible(), "new game control must still be available"

    # X starts again after the reset.
    squares.nth(8).click()
    expect(squares.nth(8)).to_have_text("X")
    expect(_indicator(page)).to_have_text("O's turn")
    board = _board(page)
    assert board[8] == "X", f"square 8 should show X after reset, board is {board}"
    assert board.count("") == 8, f"only one move after reset, board is {board}"
    assert _indicator_text(page) == "O's turn"


def test_browser_uc03_reload_starts_fresh_game(page: Page):
    """Verifies: UC-03, REQ-006-AC2"""
    page.goto(BASE + "/")

    squares = _squares(page)
    squares.nth(0).click()
    squares.nth(1).click()
    expect(squares.nth(0)).to_have_text("X")
    expect(squares.nth(1)).to_have_text("O")
    before = _board(page)
    assert before[0] == "X" and before[1] == "O", f"moves not registered before reload: {before}"

    page.reload()

    # REQ-006-AC2: no state survives the reload.
    _assert_empty_fresh_board(page)
