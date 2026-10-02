import * as SQLite from 'expo-sqlite';

import type { SqlDriver, SqlValue } from './driver';

/** The app's driver. Opened once; expo-sqlite serialises access internally. */
export const openExpoDriver = async (name = 'insuliscan.db'): Promise<SqlDriver> => {
  const db = await SQLite.openDatabaseAsync(name);
  return {
    exec: (sql) => db.execAsync(sql),
    run: async (sql, params: readonly SqlValue[] = []) => {
      await db.runAsync(sql, ...(params as SqlValue[]));
    },
    all: async <T>(sql: string, params: readonly SqlValue[] = []) =>
      db.getAllAsync<T>(sql, ...(params as SqlValue[])),
  };
};
