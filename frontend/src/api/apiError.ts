import type { ErrorInfo } from '../types';

/** A refused request, with the server's plain-words reading of why when it
 *  recognised the reason (backend/errors.py). */
export class ApiError extends Error {
  readonly info: ErrorInfo | null;
  constructor(message: string, info?: ErrorInfo | null) {
    super(message);
    this.name = 'ApiError';
    this.info = info ?? null;
  }
}

export const errorInfoOf = (e: unknown): ErrorInfo | null => (e instanceof ApiError ? e.info : null);
