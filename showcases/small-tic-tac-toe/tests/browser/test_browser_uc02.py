import os
import re

from playwright.sync_api import Page, expect

BASE = os.environ["SYSTEM_BASE_URL"]

WIN_RE = re.compile(r"X.*(?:win|won)", re.IGNORECASE)
DRAW_RE = re.compile(r"draw", re.IGNORECASE)


def _squares(page: Page):
    return page.locator(".board .square")


def _indicator(page: Page):
    return page.locator(".indicator")


def _board(page: Page):
    return [s.inner_text().strip() for s in _squares(page).all()]


def _indicator_text(page: Page):
    return _indicator(page).inner_text().strip()


def _highlighted(page: Page):
    """Indices of squares carrying the winning-line/draw highlight."""
    result = []
    for i, square in enumerate(_squares(page).all()):
        if "highlight" in (square.get_attribute("class") or ""):
            result.append(i)
    return result


def _click_sequence(page: Page, moves):
    squares = _squares(page)
    for index in moves:
        squares.nth(index).click()


def test_browser_uc02_win_is_announced_and_line_highlighted(page: Page):
    """Verifies: UC-02, REQ-003-AC1, REQ-003-AC3, REQ-003-AC4, REQ-002-AC4"""
    page.goto(BASE + "/")

    # X: 0, 1, 2 -- O: 3, 4
    _click_sequence(page, [0, 3, 1, 4, 2])

    squares = _squares(page)
    indicator = _indicator(page)

    expect(indicator).to_have_text(WIN_RE)
    board = _board(page)
    assert board[:3] == ["X", "X", "X"], f"X top row not placed, board is {board}"
    assert board.count("O") == 2, f"O should have exactly two marks, board is {board}"

    # REQ-003-AC1: the winning line is announced and highlighted.
    for i in (0, 1, 2):
        expect(squares.nth(i)).to_have_class(re.compile(r"highlight"))
    marked = _highlighted(page)
    assert set((0, 1, 2)) <= set(marked), (
        f"winning line 0,1,2 not highlighted, highlighted squares are {marked}"
    )

    text = _indicator_text(page)
    assert WIN_RE.search(text), f"result should announce X as winner, indicator is {text!r}"
    assert "turn" not in text.lower(), f"turn indicator must be replaced by the result, got {text!r}"

    # REQ-003-AC3: the final board and the highlight stay visible.
    expect(indicator).to_have_text(WIN_RE)
    board = _board(page)
    assert board[:3] == ["X", "X", "X"], f"winning line vanished, board is {board}"
    marked = _highlighted(page)
    assert set((0, 1, 2)) <= set(marked), f"highlight vanished, highlighted squares are {marked}"

    # REQ-003-AC4 / REQ-004-AC2: no further move, no turn passed.
    squares.nth(5).dispatch_event("click")
    expect(squares.nth(5)).to_have_text("")
    expect(indicator).to_have_text(WIN_RE)
    after = _board(page)
    assert after[5] == "", f"a move was made after the win, board is {after}"
    assert after.count("X") == 3 and after.count("O") == 2, f"board changed after win: {after}"
    assert _indicator_text(page) == text, "result announcement changed after a click"


def test_browser_uc02_draw_is_announced(page: Page):
    """Verifies: UC-02, REQ-003-AC2, REQ-003-AC3, REQ-003-AC4, REQ-002-AC4"""
    page.goto(BASE + "/")

    # X: 0, 2, 3, 7 -- O: 1, 4, 5, 6, 8 -- full board with no three in a row.
    _click_sequence(page, [0, 1, 2, 4, 3, 5, 7, 6, 8])

    squares = _squares(page)
    indicator = _indicator(page)

    expect(indicator).to_have_text(DRAW_RE)

    board = _board(page)
    assert all(cell in ("X", "O") for cell in board), f"board should be full, got {board}"
    # X: 0, 2, 3, 7, 8 -- O: 1, 4, 5, 6
    assert board == ["X", "O", "X", "X", "O", "O", "O", "X", "X"], (
        f"unexpected final board: {board}"
    )

    text = _indicator_text(page)
    assert DRAW_RE.search(text), f"draw should be announced, indicator is {text!r}"
    assert "turn" not in text.lower(), f"turn indicator must be replaced by the result, got {text!r}"

    # REQ-003-AC3: the full board and the announcement stay visible.
    expect(indicator).to_have_text(DRAW_RE)
    assert _board(page) == board, "the final board must stay visible after a draw"

    # REQ-003-AC4 / REQ-004-AC2: no move after the game ended.
    squares.nth(0).dispatch_event("click")
    expect(indicator).to_have_text(DRAW_RE)
    assert _board(page) == board, f"board changed after draw: {_board(page)}"
    assert _indicator_text(page) == text, "result announcement changed after a click"
