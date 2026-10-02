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
  collectCoverageFrom: ['src/**/*.{ts,tsx}'],
};
