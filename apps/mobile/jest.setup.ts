/**
 * React Native Testing Library has shipped its Jest matchers (`toBeOnTheScreen`, `toBeDisabled`,
 * `toHaveTextContent`, …) by default since v12.4, so there is no `extend-expect` entry point to
 * import any more. That is the only reason this file exists.
 *
 * It previously raised RNTL's `asyncUtilTimeout`. That was a misdiagnosis of the intermittent
 * failures, and it has been removed: the budget being exceeded was Jest's PER-TEST timeout, not
 * `waitFor`'s. Raising the latter also hides information - a `waitFor` that polls past the point
 * where the test is killed turns a useful "Unable to find an element with testID: x" into a bare
 * "Exceeded timeout", which is exactly what obscured the real cause. See `testTimeout` in
 * jest.config.js.
 */
export {};
