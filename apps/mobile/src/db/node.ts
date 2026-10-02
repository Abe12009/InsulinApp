/**
 * node:sqlite driver, for tests only. It runs the same DDL, the same CHECK constraints and the
 * same append-only triggers the app uses, so a storage test proves something about the app
 * rather than about a mock.
 */
import { DatabaseSync } from 'node:sqlite';

import type { SqlDriver, SqlValue } from './driver';

export const openNodeDriver = (path = ':memory:'): SqlDriver & { close: () => void } => {
  const db = new DatabaseSync(path);
  return {
    exec: async (sql) => {
      db.exec(sql);
    },
    run: async (sql, params: readonly SqlValue[] = []) => {
      db.prepare(sql).run(...(params as SqlValue[]));
    },
    all: async <T>(sql: string, params: readonly SqlValue[] = []) =>
      db.prepare(sql).all(...(params as SqlValue[])) as T[],
    close: () => db.close(),
  };
};
