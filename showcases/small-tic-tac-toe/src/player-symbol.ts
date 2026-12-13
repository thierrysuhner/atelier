/**
 * Implements: UC-01, UC-02, SC-01, SC-02
 *
 * PlayerSymbol identifies which player owns a move: X is player 1, O is player 2.
 * Written as a class with two singletons because Node's type stripping does not
 * support TypeScript `enum` declarations.
 */
export class PlayerSymbol {
  static readonly X: PlayerSymbol = new PlayerSymbol('X');
  static readonly O: PlayerSymbol = new PlayerSymbol('O');

  readonly value: string;

  constructor(value: string) {
    this.value = value;
  }
}
