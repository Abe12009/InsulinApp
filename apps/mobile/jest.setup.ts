/**
 * React Native Testing Library has shipped its Jest matchers (`toBeOnTheScreen`, `toBeDisabled`,
 * `toHaveTextContent`, …) by default since v12.4, so there is no `extend-expect` entry point to
 * import any more.
 *
 * What this file DOES do is raise the async-utility timeout. These tests drive a real SQLite
 * database through a React render tree, and the default 1 s `waitFor` budget expires on a loaded
 * machine - which showed up here as five suites failing under contention and passing on their own.
 * A longer budget costs nothing when the assertion succeeds quickly.
 */
import { configure } from '@testing-library/react-native';

configure({ asyncUtilTimeout: 10_000 });
