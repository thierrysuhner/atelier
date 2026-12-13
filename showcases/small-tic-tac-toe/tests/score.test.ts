import { test, expect } from 'vitest';
import fc from 'fast-check';
import { GameController } from '../src/game-controller.ts';
import type { GameView } from '../src/game-view.ts';
import { Score } from '../src/score.ts';
import { GameResult } from '../src/game-result.ts';
import { FakeView, playAll, X_TURN, O_TURN } from './helpers.ts';

/** X plays 0, 1 and 2 while O answers on 3 and 4: X wins on the top row. */
const X_WINS_TOP_ROW = [0, 3, 1, 4, 2];

/** O plays 3, 4 and 5 while X answers on 0, 1 and 8: O wins the middle row. */
const O_WINS_MIDDLE_ROW = [0, 3, 1, 4, 8, 5];

/** A full board with no three in a row: draw on the last move. */
const DRAW_MOVES = [0, 1, 2, 4, 3, 5, 7, 6, 8];

const EMPTY_BOARD = ['', '', '', '', '', '', '', '', ''];

function controller(view: FakeView): GameController {
  return new GameController(view as unknown as GameView);
}

// ------------------------------------------------- REQ-008 property helpers

/**
 * How a finished result is spelled is not part of the requirements, so the
 * property tests below replay the very finished results the game itself hands
 * to Score.record: real games are played and the recorded GameResult objects
 * are captured on the public Score.record method.
 */
type Outcome = 'x' | 'o' | 'draw';
type Results = Record<Outcome, GameResult>;

function counters(score: Score): [number, number, number] {
  return [score.getXWins(), score.getOWins(), score.getDraws()];
}

/** Plays one finished game and returns the result Score.record received. */
function playOneFinishedGame(
  moves: readonly number[],
  captured: GameResult[],
): GameResult | undefined {
  const view = new FakeView();
  controller(view);
  playAll(view, moves);
  return captured[captured.length - 1];
}

/**
 * The three finished results the game produces, taken from what the controller
 * actually records after an X win, an O win and a draw.
 */
function capturedFinishedResults(): Results {
  const captured: GameResult[] = [];
  const prototype = Score.prototype as unknown as {
    record: (this: Score, result: GameResult) => void;
  };
  const originalRecord = prototype.record;

  prototype.record = function (this: Score, result: GameResult): void {
    captured.push(result);
    originalRecord.call(this, result);
  };

  try {
    const xWins = playOneFinishedGame(X_WINS_TOP_ROW, captured);
    const oWins = playOneFinishedGame(O_WINS_MIDDLE_ROW, captured);
    const draw = playOneFinishedGame(DRAW_MOVES, captured);

    if (xWins === undefined || oWins === undefined || draw === undefined) {
      throw new Error(
        'a finished game never reached Score.record, so the running score ' +
          'cannot count it (REQ-008-AC2/AC3/AC4)',
      );
    }
    if (xWins === oWins || xWins === draw || oWins === draw) {
      throw new Error(
        'an X win, an O win and a draw are recorded with the same result, so ' +
          'the running score cannot count them separately (REQ-008-AC2/AC3/AC4)',
      );
    }

    return { x: xWins, o: oWins, draw };
  } finally {
    prototype.record = originalRecord;
  }
}

let cachedResults: Results | undefined;

/** One finished GameResult per outcome: an X win, an O win and a draw. */
function finishedResults(): Results {
  if (cachedResults === undefined) {
    cachedResults = capturedFinishedResults();
  }
  return cachedResults;
}

// ---------------------------------------------------------------- REQ-008-AC1

test('test_uc02_fresh_score_object_reports_zero_wins_and_draws', () => {
  // Verifies: REQ-008-AC1
  const score = new Score();

  expect(score.getXWins()).toBe(0);
  expect(score.getOWins()).toBe(0);
  expect(score.getDraws()).toBe(0);
});

test('test_uc02_fresh_page_shows_zero_score', () => {
  // Verifies: REQ-008-AC1, SC-04
  const view = new FakeView();
  controller(view);

  // The score handed to the page on the very first render is 0 X wins,
  // 0 O wins and 0 draws.
  expect(view.last.xWins).toBe(0);
  expect(view.last.oWins).toBe(0);
  expect(view.last.draws).toBe(0);
  // ... and the board is a fresh game.
  expect(view.last.cells).toEqual(EMPTY_BOARD);
  expect(view.last.indicator).toBe(X_TURN);
});

// ---------------------------------------------------------------- REQ-008-AC2

test('test_uc02_x_win_increments_only_the_x_count', () => {
  // Verifies: REQ-008-AC2, SC-02
  const view = new FakeView();
  const gameController = controller(view);

  playAll(view, X_WINS_TOP_ROW);

  expect(view.last.xWins).toBe(1);
  expect(view.last.oWins).toBe(0);
  expect(view.last.draws).toBe(0);
  // The win is still announced and highlighted; the score did not replace it.
  expect(view.last.highlight).toEqual([0, 1, 2]);
  expect(view.last.indicator).not.toBe(X_TURN);
  expect(view.last.indicator).not.toBe(O_TURN);
});

// ---------------------------------------------------------------- REQ-008-AC3

test('test_uc02_o_win_increments_only_the_o_count', () => {
  // Verifies: REQ-008-AC3, SC-02
  const view = new FakeView();
  const gameController = controller(view);

  playAll(view, O_WINS_MIDDLE_ROW);

  expect(view.last.cells).toEqual(['X', 'X', '', 'O', 'O', 'O', '', '', 'X']);
  expect(view.last.oWins).toBe(1);
  expect(view.last.xWins).toBe(0);
  expect(view.last.draws).toBe(0);
  expect(view.last.highlight).toEqual([3, 4, 5]);
});

// ---------------------------------------------------------------- REQ-008-AC4

test('test_uc02_draw_increments_only_the_draw_count', () => {
  // Verifies: REQ-008-AC4, SC-02
  const view = new FakeView();
  const gameController = controller(view);

  playAll(view, DRAW_MOVES);

  expect(view.last.cells.every((symbol) => symbol !== '')).toBe(true);
  expect(view.last.draws).toBe(1);
  expect(view.last.xWins).toBe(0);
  expect(view.last.oWins).toBe(0);
});

// ------------------------------------------- REQ-008 property (Score.record)

test('test_uc02_score_record_counts_each_finished_result_exactly_once', () => {
  // Verifies: REQ-008-AC2, REQ-008-AC3, REQ-008-AC4
  const results = finishedResults();
  fc.assert(
    fc.property(
      fc.array(fc.constantFrom('x', 'o', 'draw') as fc.Arbitrary<'x' | 'o' | 'draw'>, {
        maxLength: 40,
      }),
      (outcomes) => {
        const score = new Score();
        for (const outcome of outcomes) {
          score.record(results[outcome]);
        }

        const xWins = outcomes.filter((outcome) => outcome === 'x').length;
        const oWins = outcomes.filter((outcome) => outcome === 'o').length;
        const draws = outcomes.filter((outcome) => outcome === 'draw').length;

        expect(score.getXWins()).toBe(xWins);
        expect(score.getOWins()).toBe(oWins);
        expect(score.getDraws()).toBe(draws);
        expect(score.getXWins() + score.getOWins() + score.getDraws()).toBe(outcomes.length);
      },
    ),
    { seed: 42, numRuns: 100 },
  );
});

test('test_uc02_score_record_changes_exactly_one_counter_per_result', () => {
  // Verifies: REQ-008-AC2, REQ-008-AC3, REQ-008-AC4
  const results = finishedResults();
  fc.assert(
    fc.property(
      fc.array(fc.constantFrom('x', 'o', 'draw') as fc.Arbitrary<'x' | 'o' | 'draw'>, {
        maxLength: 25,
      }),
      (outcomes) => {
        const score = new Score();
        let previous = counters(score);

        for (const outcome of outcomes) {
          score.record(results[outcome]);
          const current = counters(score);
          const increases = current.map((count, index) => count - previous[index]);

          // Recording one finished game raises exactly one counter, by exactly
          // one: it never changes more than one counter and never loses a win.
          expect(increases.filter((increase) => increase !== 0)).toHaveLength(1);
          expect(increases.filter((increase) => increase === 1)).toHaveLength(1);
          expect(increases.every((increase) => increase === 0 || increase === 1)).toBe(true);

          previous = current;
        }

        expect(previous).toEqual([
          outcomes.filter((outcome) => outcome === 'x').length,
          outcomes.filter((outcome) => outcome === 'o').length,
          outcomes.filter((outcome) => outcome === 'draw').length,
        ]);
      },
    ),
    { seed: 42, numRuns: 100 },
  );
});

// ------------------------------------------------- REQ-008 (a move, no result)

test('test_uc02_non_ending_move_leaves_the_score_unchanged', () => {
  // Verifies: REQ-008, REQ-002-AC2
  const view = new FakeView();
  const gameController = controller(view);

  // Build up a score of one X win, then start a new game.
  playAll(view, X_WINS_TOP_ROW);
  gameController.handleNewGame();
  expect(view.last.xWins).toBe(1);

  // Moves that end nothing must not touch the score.
  gameController.handleSquareClick(4);
  expect(view.last.indicator).toBe(O_TURN);
  gameController.handleSquareClick(0);
  expect(view.last.indicator).toBe(X_TURN);

  expect(view.last.xWins).toBe(1);
  expect(view.last.oWins).toBe(0);
  expect(view.last.draws).toBe(0);
});

test('test_uc02_ended_game_counts_the_result_exactly_once', () => {
  // Verifies: REQ-008-AC2, REQ-004-AC2
  const view = new FakeView();
  const gameController = controller(view);

  playAll(view, X_WINS_TOP_ROW);
  expect(view.last.xWins).toBe(1);

  // Clicks after the game ended are ignored and must not score again.
  gameController.handleSquareClick(5);
  gameController.handleSquareClick(6);

  expect(view.last.xWins).toBe(1);
  expect(view.last.oWins).toBe(0);
  expect(view.last.draws).toBe(0);
  expect(view.last.cells).toEqual(['X', 'X', 'X', 'O', 'O', '', '', '', '']);
});

test('test_uc02_score_adds_up_each_finished_game', () => {
  // Verifies: REQ-008-AC2, REQ-008-AC3, REQ-008-AC4
  const view = new FakeView();
  const gameController = controller(view);

  playAll(view, X_WINS_TOP_ROW);
  expect([view.last.xWins, view.last.oWins, view.last.draws]).toEqual([1, 0, 0]);

  gameController.handleNewGame();
  playAll(view, O_WINS_MIDDLE_ROW);
  expect([view.last.xWins, view.last.oWins, view.last.draws]).toEqual([1, 1, 0]);

  gameController.handleNewGame();
  playAll(view, DRAW_MOVES);
  expect([view.last.xWins, view.last.oWins, view.last.draws]).toEqual([1, 1, 1]);

  gameController.handleNewGame();
  expect(view.last.cells).toEqual(EMPTY_BOARD);
  expect(view.last.indicator).toBe(X_TURN);
  expect([view.last.xWins, view.last.oWins, view.last.draws]).toEqual([1, 1, 1]);
});

// ------------------------------------------------- REQ-008 / REQ-006-AC1

test('test_uc03_new_game_keeps_the_running_score', () => {
  // Verifies: REQ-008, REQ-006-AC1, SC-03
  const view = new FakeView();
  const gameController = controller(view);

  playAll(view, X_WINS_TOP_ROW);
  expect(view.last.xWins).toBe(1);

  gameController.handleNewGame();

  // The board is cleared and X starts again ...
  expect(view.last.cells).toEqual(EMPTY_BOARD);
  expect(view.last.highlight).toEqual([]);
  expect(view.last.indicator).toBe(X_TURN);
  // ... and the running score of the page session is kept.
  expect(view.last.xWins).toBe(1);
  expect(view.last.oWins).toBe(0);
  expect(view.last.draws).toBe(0);
});

test('test_uc03_new_game_during_play_keeps_the_running_score', () => {
  // Verifies: REQ-008, REQ-005-AC2
  const view = new FakeView();
  const gameController = controller(view);

  playAll(view, DRAW_MOVES);
  expect(view.last.draws).toBe(1);

  gameController.handleSquareClick(0);
  gameController.handleSquareClick(4);
  gameController.handleNewGame();

  expect(view.last.cells).toEqual(EMPTY_BOARD);
  expect(view.last.indicator).toBe(X_TURN);
  expect(view.last.xWins).toBe(0);
  expect(view.last.oWins).toBe(0);
  expect(view.last.draws).toBe(1);
});

// ------------------------------------------------- REQ-008 / REQ-006-AC2

test('test_uc03_reloading_the_page_resets_the_score', () => {
  // Verifies: REQ-008, REQ-006-AC2
  const firstView = new FakeView();
  const firstController = controller(firstView);

  playAll(firstView, X_WINS_TOP_ROW);
  firstController.handleNewGame();
  playAll(firstView, DRAW_MOVES);
  expect([firstView.last.xWins, firstView.last.oWins, firstView.last.draws]).toEqual([1, 0, 1]);

  // A reload is a brand new page: brand new view, controller and score.
  const reloadedView = new FakeView();
  controller(reloadedView);

  expect(reloadedView.last.xWins).toBe(0);
  expect(reloadedView.last.oWins).toBe(0);
  expect(reloadedView.last.draws).toBe(0);
  expect(reloadedView.last.cells).toEqual(EMPTY_BOARD);
  expect(reloadedView.last.indicator).toBe(X_TURN);
});
