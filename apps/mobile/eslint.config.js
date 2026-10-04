const expoConfig = require('eslint-config-expo/flat');

/**
 * Globals Node and browsers provide but Hermes does not. Using any of them bare compiles, type-checks
 * and passes every Jest test (Node has them all), then crashes on a phone.
 *
 * This rule exists because exactly that happened: `src/ids.ts` called `crypto.getRandomValues` and
 * crashed on "Save settings" with `ReferenceError: Property 'crypto' doesn't exist`. See src/ids.ts
 * and tests/hermes.test.ts.
 *
 * Accessing them through `globalThis` is deliberately still allowed - that is explicit feature
 * detection with a fallback, which is the correct pattern, and the rule only flags bare identifiers.
 */
const HERMES_ABSENT_GLOBALS = [
  ['crypto', 'Hermes has no crypto global. Use newId() from src/ids.ts, or feature-detect via globalThis.crypto.'],
  ['Buffer', 'Hermes has no Buffer. Use Uint8Array.'],
  ['process', 'Hermes has no process. Use expo-constants or a module-level constant.'],
  ['structuredClone', 'Not in Hermes. Clone explicitly.'],
  ['TextEncoder', 'Not in Hermes without a polyfill.'],
  ['TextDecoder', 'Not in Hermes without a polyfill.'],
  ['localStorage', 'Not in React Native. Use the SqlDriver in src/db/.'],
  ['sessionStorage', 'Not in React Native. Use the SqlDriver in src/db/.'],
  ['window', 'Not in React Native. Use Dimensions or Platform.'],
  ['document', 'Not in React Native.'],
  ['__dirname', 'Not in a bundled app.'],
  ['setImmediate', 'Not guaranteed in Hermes. Use setTimeout(fn, 0).'],
].map(([name, message]) => ({ name, message: `${message} (no-restricted-globals, see eslint.config.js)` }));

module.exports = [
  ...expoConfig,
  { ignores: ['node_modules/**', 'coverage/**', '.expo/**'] },
  {
    rules: {
      // The whole point of this app is that it does no dose arithmetic of its own.
      'no-restricted-syntax': [
        'error',
        {
          selector: "ImportDeclaration[source.value='@insuliscan/dosing-engine'] ImportSpecifier[imported.name='roundToIncrement']",
          message:
            'The app must not round doses itself - use the engine result. See apps/mobile/README.md.',
        },
      ],
      'no-restricted-globals': ['error', ...HERMES_ABSENT_GLOBALS],
    },
  },
  {
    // Node-only by design and never bundled into the app: the test-only driver, the test suites, the
    // soak script and the config files. These globals exist there and are the point.
    files: ['src/db/node.ts', 'tests/**', 'scripts/**', '*.config.js', '*.config.ts'],
    rules: { 'no-restricted-globals': 'off' },
  },
];
