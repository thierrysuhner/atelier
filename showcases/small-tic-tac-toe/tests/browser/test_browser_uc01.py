import os
import re

from playwright.sync_api import Page, expect

BASE = os.environ["SYSTEM_BASE_URL"]


def _squares(page: Page):
    return page.locator(".board .square")


def _indicator(page: Page):
    return page.locator(".indicator")


def _board(page: Page):
    """The 9 square texts, left to right, top to bottom."""
    return [s.inner_text().strip() for s in _squares(page).all()]


def _indicator_text(page: Page):
    return _indicator(page).inner_text().strip()


def test_browser_uc01_make_a_move(page: Page):
    """Verifies: UC-01, REQ-001-AC1, REQ-001-AC3, REQ-002-AC1, REQ-002-AC2, REQ-002-AC3"""
    page.goto(BASE + "/")

    squares = _squares(page)
    expect(squares).to_have_count(9)

    # REQ-001-AC3 / REQ-002-AC1: fresh game is empty and X moves first.
    expect(_indicator(page)).to_have_text("X's turn")
    assert _board(page) == [""] * 9, f"fresh board should be empty, got {_board(page)}"
    assert _indicator_text(page) == "X's turn"

    # REQ-001-AC1 / REQ-002-AC3: X's move shows X and passes the turn to O.
    squares.nth(0).click()
    expect(squares.nth(0)).to_have_text("X")
    expect(_indicator(page)).to_have_text("O's turn")
    assert _board(page)[0] == "X", f"square 0 should show X, board is {_board(page)}"
    assert _indicator_text(page) == "O's turn"

    # REQ-002-AC3: player 2 places O.
    squares.nth(4).click()
    expect(squares.nth(4)).to_have_text("O")
    expect(_indicator(page)).to_have_text("X's turn")
    board = _board(page)
    assert board[4] == "O", f"square 4 should show O, board is {board}"
    assert board[0] == "X", f"square 0 should still show X, board is {board}"
    assert board.count("") == 7, f"exactly two squares filled, board is {board}"
    assert _indicator_text(page) == "X's turn"

    # Turn alternates again.
    squares.nth(8).click()
    expect(squares.nth(8)).to_have_text("X")
    expect(_indicator(page)).to_have_text("O's turn")
    board = _board(page)
    assert board[8] == "X", f"square 8 should show X, board is {board}"
    assert board.count("X") == 2 and board.count("O") == 1, f"wrong symbols: {board}"
    assert _indicator_text(page) == "O's turn"


def test_browser_uc01_occupied_square_is_ignored(page: Page):
    """Verifies: UC-01, REQ-004-AC1, REQ-002-AC2"""
    page.goto(BASE + "/")

    squares = _squares(page)

    squares.nth(0).click()
    expect(squares.nth(0)).to_have_text("X")
    squares.nth(1).click()
    expect(squares.nth(1)).to_have_text("O")
    expect(_indicator(page)).to_have_text("X's turn")
    assert _indicator_text(page) == "X's turn"
    before = _board(page)
    assert before[0] == "X" and before[1] == "O", f"unexpected board: {before}"

    # Clicking the square that already holds X must change nothing.
    squares.nth(0).dispatch_event("click")
    expect(squares.nth(0)).to_have_text("X")
    expect(squares.nth(1)).to_have_text("O")
    expect(_indicator(page)).to_have_text("X's turn")

    after = _board(page)
    assert after == before, f"occupied square click changed the board: {before} -> {after}"
    assert _indicator_text(page) == "X's turn"
    for i in (2, 3, 4, 5, 6, 7, 8):
        assert after[i] == "", f"square {i} should be empty, board is {after}"

    # The game is still playable by the correct player.
    squares.nth(2).click()
    expect(squares.nth(2)).to_have_text("X")
    expect(_indicator(page)).to_have_text("O's turn")
    final = _board(page)
    assert final[2] == "X", f"square 2 should show X, board is {final}"
    assert final.count("O") == 1, f"no extra O may appear, board is {final}"
    assert _indicator_text(page) == "O's turn"
