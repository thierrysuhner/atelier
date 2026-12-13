/**
 * Implements: UC-02, SC-02, REQ-008-AC2, REQ-008-AC3, REQ-008-AC4
 *
 * GameResult is a finished game result as counted by Score: a win for X, a win
 * for O, or a draw.
 * Written as a class with three singletons because Node's type stripping does
 * not support TypeScript `enum` declarations.
 */
export class GameResult {
  static readonly X_WIN: GameResult = new GameResult('X_WIN');
  static readonly O_WIN: GameResult = new GameResult('O_WIN');
  static readonly DRAW: GameResult = new GameResult('DRAW');

  readonly value: string;

  constructor(value: string) {
    this.value = value;
  }
}
