/**
 * Implements: UC-02, SC-01, SC-02
 *
 * WinKind is the outcome of one board evaluation: a win, a draw, or neither.
 * Written as a class with three singletons because Node's type stripping does
 * not support TypeScript `enum` declarations.
 */
export class WinKind {
  static readonly NONE: WinKind = new WinKind('NONE');
  static readonly WIN: WinKind = new WinKind('WIN');
  static readonly DRAW: WinKind = new WinKind('DRAW');

  readonly value: string;

  constructor(value: string) {
    this.value = value;
  }
}
