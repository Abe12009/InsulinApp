/**
 * The entire surface the repository needs from a database. Two implementations:
 * `expo.ts` over expo-sqlite for the app, `node.ts` over node:sqlite for the tests - so the
 * tests run the real schema and the real triggers rather than a mock.
 */
export interface SqlDriver {
  exec: (sql: string) => Promise<void>;
  run: (sql: string, params?: readonly SqlValue[]) => Promise<void>;
  all: <T>(sql: string, params?: readonly SqlValue[]) => Promise<T[]>;
}

export type SqlValue = string | number | null;
