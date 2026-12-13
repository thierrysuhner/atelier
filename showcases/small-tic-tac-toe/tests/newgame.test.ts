import { test, expect } from 'vitest';
import { Game } from '../src/game.ts';
import { GameController } from '../src/game-controller.ts';
import type { GameView } from '../src/game-view.ts';
import {
  FakeView,
  cellSymbols,
  playerText,
  sortedIndices,
  playAll,
  X_TURN,
  O_TURN,
} from './helpers.ts';

const X_WINS_TOP_ROW = [0, 3, 1, 4, 2];
const DRAW_MOVES = [0, 1, 2, 4, 3, 5, 7, 6, 8];
const EMPTY_BOARD = ['', '', '', '', '', '', '', '', ''];

function controller(view: FakeView): GameController {
  return new GameController(view as unknown as GameView);
}

// ---------------------------------------------------------------- REQ-005-AC1

test('test_uc03_new_game_after_a_finished_game_clears_the_board', () => {
  // Verifies: REQ-005-AC1, SC-03
  const view = new FakeView();
  const gameController = controller(view);

  playAll(view, X_WINS_TOP_ROW);
  expect(view.last.cells).not.toEqual(EMPTY_BOARD);

  gameController.handleNewGame();

  expect(view.last.cells).toEqual(EMPTY_BOARD);
  expect(view.last.indicator).toBe(X_TURN);
  expect(view.last.highlight).toEqual([]);
});

test('test_uc03_new_game_after_a_draw_clears_the_board', () => {
  // Verifies: REQ-005-AC1
  const view = new FakeView();
  const gameController = controller(view);

  playAll(view, DRAW_MOVES);
  gameController.handleNewGame();

  expect(view.last.cells).toEqual(EMPTY_BOARD);
  expect(view.last.indicator).toBe(X_TURN);
  expect(view.last.highlight).toEqual([]);
});

test('test_uc03_reset_on_a_finished_game_reports_a_fresh_game', () => {
  // Verifies: REQ-005-AC1
  const game = new Game();
  for (const index of X_WINS_TOP_ROW) {
    game.playMove(index);
  }

  game.reset();

  expect(cellSymbols(game.getCells())).toEqual(EMPTY_BOARD);
  expect(playerText(game.getCurrentPlayer())).toBe('X');
  expect(sortedIndices(game.getHighlight())).toEqual([]);
  expect(game.playMove(0).ignored).toBe(false);
});

// ---------------------------------------------------------------- REQ-005-AC2

test('test_uc03_new_game_during_play_clears_the_board_immediately', () => {
  // Verifies: REQ-005-AC2, SC-03
  const view = new FakeView();
  const gameController = controller(view);

  gameController.handleSquareClick(0);
  gameController.handleSquareClick(4);
  gameController.handleSquareClick(8);
  expect(view.last.indicator).toBe(O_TURN);

  gameController.handleNewGame();

  expect(view.last.cells).toEqual(EMPTY_BOARD);
  expect(view.last.indicator).toBe(X_TURN);
  expect(view.last.highlight).toEqual([]);

  gameController.handleSquareClick(0);
  expect(view.last.cells[0]).toBe('X');
});

// ---------------------------------------------------------------- REQ-005-AC3

test('test_uc03_new_game_control_is_bound_when_the_page_loads', () => {
  // Verifies: REQ-005-AC3, SC-04
  const view = new FakeView();
  controller(view);

  expect(view.hasNewGameHandler).toBe(true);
});

test('test_uc03_new_game_control_works_before_during_and_after_a_game', () => {
  // Verifies: REQ-005-AC3
  const view = new FakeView();
  controller(view);

  view.activateNewGame();
  expect(view.last.cells).toEqual(EMPTY_BOARD);
  expect(view.last.indicator).toBe(X_TURN);

  view.click(0);
  view.activateNewGame();
  expect(view.last.cells).toEqual(EMPTY_BOARD);
  expect(view.last.indicator).toBe(X_TURN);

  playAll(view, X_WINS_TOP_ROW);
  view.activateNewGame();
  expect(view.last.cells).toEqual(EMPTY_BOARD);
  expect(view.last.indicator).toBe(X_TURN);
  expect(view.last.highlight).toEqual([]);
});

// ---------------------------------------------------------------- REQ-006-AC1

test('test_uc03_new_game_shows_no_results_from_earlier_games', () => {
  // Verifies: REQ-006-AC1, REQ-008, SC-03
  // After several finished games a new game shows no per-game history or past
  // results: only the running score of the page session is kept.
  const view = new FakeView();
  const gameController = controller(view);

  playAll(view, X_WINS_TOP_ROW);
  gameController.handleNewGame();
  playAll(view, DRAW_MOVES);
  gameController.handleNewGame();
  playAll(view, X_WINS_TOP_ROW);
  gameController.handleNewGame();

  // Nothing of the earlier games is on the board ...
  expect(view.last.cells).toEqual(EMPTY_BOARD);
  expect(view.last.highlight).toEqual([]);
  expect(view.last.indicator).toBe(X_TURN);
  expect(view.last.indicator).not.toMatch(/\d/);
  expect(view.last.indicator.toLowerCase()).not.toContain('win');
  expect(view.last.indicator.toLowerCase()).not.toContain('draw');

  // ... but the running score of those three games is still shown.
  expect(view.last.xWins).toBe(2);
  expect(view.last.oWins).toBe(0);
  expect(view.last.draws).toBe(1);
});

test('test_uc03_game_keeps_no_scores_between_games', () => {
  // Verifies: REQ-006-AC1, REQ-008, SC-03
  // The Game itself keeps no history, while the page-session score survives a
  // new game.
  const game = new Game();
  for (const index of X_WINS_TOP_ROW) {
    game.playMove(index);
  }

  game.reset();

  expect(cellSymbols(game.getCells())).toEqual(EMPTY_BOARD);
  expect(playerText(game.getCurrentPlayer())).toBe('X');
  expect(sortedIndices(game.getHighlight())).toEqual([]);
  const statusAfterReset = String((game.getStatus() as any)?.value ?? game.getStatus());
  expect(statusAfterReset).not.toMatch(/won|x wins|winner/i);

  // The running score is kept across the new game, and nothing else is.
  const view = new FakeView();
  const gameController = controller(view);
  playAll(view, X_WINS_TOP_ROW);
  expect(view.last.xWins).toBe(1);

  gameController.handleNewGame();

  expect(view.last.cells).toEqual(EMPTY_BOARD);
  expect(view.last.highlight).toEqual([]);
  expect(view.last.indicator).toBe(X_TURN);
  expect(view.last.xWins).toBe(1);
  expect(view.last.oWins).toBe(0);
  expect(view.last.draws).toBe(0);
});

// ---------------------------------------------------------------- REQ-006-AC2

test('test_uc04_reloading_the_page_gives_a_fresh_empty_game', () => {
  // Verifies: REQ-006-AC2
  const firstView = new FakeView();
  const firstController = controller(firstView);
  firstController.handleSquareClick(0);
  firstController.handleSquareClick(1);

  // A reload is a brand new page: brand new view and controller.
  const reloadedView = new FakeView();
  controller(reloadedView);

  expect(reloadedView.last.cells).toEqual(EMPTY_BOARD);
  expect(reloadedView.last.indicator).toBe(X_TURN);
  expect(reloadedView.last.highlight).toEqual([]);
});

test('test_uc04_reloading_after_a_finished_game_gives_a_fresh_game', () => {
  // Verifies: REQ-006-AC2
  const firstView = new FakeView();
  controller(firstView);
  playAll(firstView, X_WINS_TOP_ROW);
  expect(firstView.last.highlight).toEqual([0, 1, 2]);

  const reloadedView = new FakeView();
  controller(reloadedView);

  expect(reloadedView.last.cells).toEqual(EMPTY_BOARD);
  expect(reloadedView.last.indicator).toBe(X_TURN);
  expect(reloadedView.last.highlight).toEqual([]);
});

test('test_uc04_game_state_is_not_shared_between_instances', () => {
  // Verifies: REQ-006-AC2
  const first = new Game();
  first.playMove(0);
  first.playMove(1);

  const second = new Game();

  expect(cellSymbols(second.getCells())).toEqual(EMPTY_BOARD);
  expect(playerText(second.getCurrentPlayer())).toBe('X');
  expect(cellSymbols(first.getCells())[0]).toBe('X');
});
