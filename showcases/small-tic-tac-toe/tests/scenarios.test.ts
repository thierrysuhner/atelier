import { test, expect } from 'vitest';
import { GameController } from '../src/game-controller.ts';
import type { GameView } from '../src/game-view.ts';
import { FakeView, playAll, X_TURN, O_TURN } from './helpers.ts';

const EMPTY_BOARD = ['', '', '', '', '', '', '', '', ''];
const X_WINS_TOP_ROW = [0, 3, 1, 4, 2];

function controller(view: FakeView): GameController {
  return new GameController(view as unknown as GameView);
}

// ------------------------------------------------------------------- SC-01

test('test_uc01_scenario_player_makes_a_move', () => {
  // Verifies: SC-01, REQ-001-AC1, REQ-002-AC2
  const view = new FakeView();
  const gameController = controller(view);

  gameController.handleSquareClick(4);

  expect(view.last.cells).toEqual(['', '', '', '', 'X', '', '', '', '']);
  expect(view.last.indicator).toBe(O_TURN);
  expect(view.last.highlight).toEqual([]);

  gameController.handleSquareClick(0);

  expect(view.last.cells).toEqual(['O', '', '', '', 'X', '', '', '', '']);
  expect(view.last.indicator).toBe(X_TURN);
});

// ------------------------------------------------------------------- SC-02

test('test_uc02_scenario_move_completes_a_line', () => {
  // Verifies: SC-02, REQ-003-AC1, REQ-003-AC4
  const view = new FakeView();
  const gameController = controller(view);

  playAll(view, X_WINS_TOP_ROW);

  expect(view.last.cells).toEqual(['X', 'X', 'X', 'O', 'O', '', '', '', '']);
  expect(view.last.highlight).toEqual([0, 1, 2]);
  expect(view.last.indicator).not.toBe(X_TURN);
  expect(view.last.indicator).not.toBe(O_TURN);
  expect(view.last.indicator.toUpperCase()).toContain('X');
});

// ------------------------------------------------------------------- SC-03

test('test_uc03_scenario_player_starts_a_new_game', () => {
  // Verifies: SC-03, REQ-005-AC1, REQ-005-AC2
  const view = new FakeView();
  const gameController = controller(view);

  gameController.handleSquareClick(0);
  gameController.handleSquareClick(1);
  gameController.handleNewGame();

  expect(view.last.cells).toEqual(EMPTY_BOARD);
  expect(view.last.indicator).toBe(X_TURN);
  expect(view.last.highlight).toEqual([]);

  playAll(view, X_WINS_TOP_ROW);
  gameController.handleNewGame();

  expect(view.last.cells).toEqual(EMPTY_BOARD);
  expect(view.last.indicator).toBe(X_TURN);
  expect(view.last.highlight).toEqual([]);
});

// ------------------------------------------------------------------- SC-04

test('test_uc04_scenario_page_opens_on_an_empty_board_ready_to_play', () => {
  // Verifies: SC-04, REQ-001-AC3, REQ-002-AC1
  const view = new FakeView();
  const gameController = controller(view);

  expect(view.hasNewGameHandler).toBe(true);
  expect(view.hasSquareHandler(0)).toBe(true);
  expect(view.hasSquareHandler(4)).toBe(true);
  expect(view.hasSquareHandler(8)).toBe(true);
  expect(view.last.cells).toEqual(EMPTY_BOARD);
  expect(view.last.indicator).toBe(X_TURN);
  expect(view.last.highlight).toEqual([]);

  gameController.handleSquareClick(0);
  expect(view.last.cells[0]).toBe('X');
});

// ---------------------------------------------------------------- REQ-007-AC1

test('test_uc04_game_is_playable_with_only_local_objects', () => {
  // Verifies: REQ-007-AC1
  const view = new FakeView();
  const gameController = controller(view);

  playAll(view, X_WINS_TOP_ROW);
  expect(view.last.highlight).toEqual([0, 1, 2]);

  gameController.handleNewGame();
  expect(view.last.cells).toEqual(EMPTY_BOARD);
  expect(view.last.indicator).toBe(X_TURN);
});
