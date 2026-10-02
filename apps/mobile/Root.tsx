/**
 * Opens the real expo-sqlite driver and hands it to the app.
 *
 * Kept out of App.tsx so the tests never need to mock expo-sqlite: they pass the node:sqlite
 * driver instead and run the same schema.
 */
import { useEffect, useState } from 'react';

import App from './App';
import type { SqlDriver } from './src/db/driver';
import { openExpoDriver } from './src/db/expo';

export const Root = () => {
  const [driver, setDriver] = useState<SqlDriver | null>(null);

  useEffect(() => {
    let cancelled = false;
    void openExpoDriver().then((opened) => {
      if (!cancelled) setDriver(opened);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  return driver === null ? <App /> : <App driver={driver} />;
};

export default Root;
