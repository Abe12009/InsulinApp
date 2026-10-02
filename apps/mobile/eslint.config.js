const expoConfig = require('eslint-config-expo/flat');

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
    },
  },
];
