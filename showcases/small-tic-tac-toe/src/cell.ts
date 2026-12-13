/**
 * Implements: UC-01, UC-02, SC-01, SC-02
 *
 * Cell is the content of one square of the board: EMPTY, X or O.
 * Written as a class with three singletons because Node's type stripping does
 * not support TypeScript `enum` declarations.
 */
export class Cell {
  static readonly EMPTY: Cell = new Cell('EMPTY');
  static readonly X: Cell = new Cell('X');
  static readonly O: Cell = new Cell('O');

  readonly value: string;

  constructor(value: string) {
    this.value = value;
  }
}
