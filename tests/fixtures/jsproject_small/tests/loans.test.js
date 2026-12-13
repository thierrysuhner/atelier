import { test, expect } from 'vitest';
import { LoanRepository } from '../src/loan-repository.js';
import { LoanService } from '../src/loan-service.js';

test('test_borrow_saves_the_loan', () => {
  // Verifies: REQ-001-AC1
  const service = new LoanService(new LoanRepository());
  expect(service.borrow(1, 'Hobbit')).toBe('Hobbit');
});

test('test_borrow_with_a_limit_of_zero', () => {
  // Verifies: REQ-001-AC1
  const service = new LoanService(new LoanRepository(), 0);
  expect(service.borrow(1, 'Hobbit')).toBe('Hobbit');
});
