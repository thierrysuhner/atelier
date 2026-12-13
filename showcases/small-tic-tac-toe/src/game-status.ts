/**
 * Implements: UC-01, UC-02, UC-03, SC-01, SC-02, SC-03
 *
 * GameStatus is the state of a game: still being played, won, or drawn.
 * Written as a class with three singletons because Node's type stripping does
 * not support TypeScript `enum` declarations.
 */
export class GameStatus {
  static readonly IN_PROGRESS: GameStatus = new GameStatus('IN_PROGRESS');
  static readonly WIN: GameStatus = new GameStatus('WIN');
  static readonly DRAW: GameStatus = new GameStatus('DRAW');

  readonly value: string;

  constructor(value: string) {
    this.value = value;
  }
}
