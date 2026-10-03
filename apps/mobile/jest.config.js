/**
 * jest-expo transforms React Native + Expo modules; the engine is mapped to its TypeScript
 * source so the app tests exercise exactly the code the engine's own tests do.
 */
module.exports = {
  preset: 'jest-expo',
  setupFilesAfterEnv: ['<rootDir>/jest.setup.ts'],
  moduleNameMapper: {
    '^@insuliscan/dosing-engine$': '<rootDir>/../../packages/dosing-engine/src/index.ts',
  },
  testMatch: ['<rootDir>/tests/**/*.test.ts?(x)'],
  /**
   * Jest's default is 5000 ms, which the FIRST component render in each file exceeds whenever the
   * transform cache is cold - the whole React Native + Expo module graph is compiled on that first
   * render. Reproduced deterministically with `jest --clearCache && jest`: 5 of 7 suites failed, 3
   * times out of 3, and the 5 were exactly the 5 that render a component. The two suites that only
   * touch the database passed.
   *
   * This is not papering over slow tests. A warm run finishes in 13-22 s and no individual test
   * comes close to this budget; it exists for the cold-cache case, which is what CI and a developer
   * who just edited several files both hit.
   */
  testTimeout: 30000,
  collectCoverageFrom: ['src/**/*.{ts,tsx}'],
};
