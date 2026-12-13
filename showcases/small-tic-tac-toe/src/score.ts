import { GameResult } from './game-result.ts';

/**
 * Implements: UC-02, UC-03
 *
 * Score keeps the running score of the page session: how many games X won, how
 * many games O won and how many games were drawn. Nothing is read from or
 * written to any storage, so the score starts at zero on every page load.
 */
export class Score {
  xWins: number;
  oWins: number;
  draws: number;

  /**
   * Implements: UC-04, UC-02, UC-03, SC-04, REQ-008-AC1
   *
   * POST: xWins, oWins and draws are all 0; no value is read from
   * localStorage, sessionStorage, cookies or any other storage.
   */
  constructor() {
    this.xWins = 0;
    this.oWins = 0;
    this.draws = 0;
    this.Score();
  }

  /**
   * Implements: UC-04, UC-02, UC-03, SC-04, REQ-008-AC1
   *
   * Creates an all-zero running score for the page session.
   * POST: xWins, oWins and draws are all 0; no value is read from
   * localStorage, sessionStorage, cookies or any other storage.
   */
  Score(): void {
    this.xWins = 0;
    this.oWins = 0;
    this.draws = 0;
  }

  /**
   * Implements: UC-02, UC-03, SC-02, REQ-008-AC2, REQ-008-AC3, REQ-008-AC4
   *
   * PRE: result is a finished game result: X_WIN, O_WIN or DRAW, and the
   * caller passes each finished game exactly once.
   * POST: exactly one counter increases by exactly one: xWins for X_WIN, oWins
   * for O_WIN and draws for DRAW; the other two counters are unchanged.
   */
  record(result: GameResult): void {
    if (result === GameResult.X_WIN) {
      this.xWins += 1;
    } else if (result === GameResult.O_WIN) {
      this.oWins += 1;
    } else if (result === GameResult.DRAW) {
      this.draws += 1;
    }
  }

  /**
   * Implements: UC-02, UC-03, REQ-008-AC1, REQ-008-AC2
   *
   * POST: returns xWins, which is 0 after construction and unchanged by a new
   * game.
   */
  getXWins(): number {
    return this.xWins;
  }

  /**
   * Implements: UC-02, UC-03, REQ-008-AC1, REQ-008-AC3
   *
   * POST: returns oWins, which is 0 after construction and unchanged by a new
   * game.
   */
  getOWins(): number {
    return this.oWins;
  }

  /**
   * Implements: UC-02, UC-03, REQ-008-AC1, REQ-008-AC4
   *
   * POST: returns draws, which is 0 after construction and unchanged by a new
   * game.
   */
  getDraws(): number {
    return this.draws;
  }
}
