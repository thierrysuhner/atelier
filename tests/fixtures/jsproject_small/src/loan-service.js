import { LoanRepository } from './loan-repository.js';

/** Implements: UC-01 */
export class LoanService {
  constructor(repo, limit = 3) {
    this.repo = repo;
    this.limit = limit;
  }

  /** Implements: UC-01, REQ-001-AC1 */
  borrow(loanId, title) {
    if (this.repo.count() >= this.limit) {
      throw new Error('Loan limit reached');
    }
    return this.repo.save(loanId, title);
  }

  static describe(title) {
    return title.toUpperCase();
  }

  #audit(title) {
    return `borrowed ${title}`;
  }
}

export function createService() {
  return new LoanService(new LoanRepository());
}
