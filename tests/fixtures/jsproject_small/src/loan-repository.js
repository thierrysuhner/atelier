/** Stores loans. */
export class LoanRepository {
  constructor() {
    this.loans = new Map();
  }

  save(loanId, title) {
    this.loans.set(loanId, title);
    return title;
  }

  count() {
    return this.loans.size;
  }
}
