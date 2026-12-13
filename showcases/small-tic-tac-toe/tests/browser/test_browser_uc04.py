import os

from playwright.sync_api import Page, expect

BASE = os.environ["SYSTEM_BASE_URL"]


def test_browser_uc04_open_local_game_and_play(page: Page):
    """Verifies: UC-04, REQ-007-AC1, REQ-001-AC3, REQ-002-AC1"""
    response = page.goto(BASE + "/")
    assert response is not None and response.ok

    expect(page).to_have_title("Tic-tac-toe")

    squares = page.locator(".board .square")
    expect(squares).to_have_count(9)
    expect(page.locator(".new-game")).to_be_visible()
    expect(page.locator(".indicator")).to_have_text("X's turn")

    # The client-side game keeps working without any further network access.
    page.context.set_offline(True)
    try:
        squares.nth(0).click()
        expect(squares.nth(0)).to_have_text("X")
        expect(page.locator(".indicator")).to_have_text("O's turn")

        squares.nth(4).click()
        expect(squares.nth(4)).to_have_text("O")
        expect(page.locator(".indicator")).to_have_text("X's turn")
    finally:
        page.context.set_offline(False)
