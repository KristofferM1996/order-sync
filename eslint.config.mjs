// Finds mistakes in the demo page's JavaScript: npx eslint@10.17.0 site/app.js
const browser = ['window', 'document', 'matchMedia', 'innerWidth', 'setTimeout', 'clearTimeout'];

export default [{
  files: ['site/app.js'],
  languageOptions: { sourceType: 'script', globals: Object.fromEntries(browser.map(name => [name, 'readonly'])) },
  rules: {
    'no-undef': 'error', 'no-unused-vars': 'error', 'no-const-assign': 'error', 'no-redeclare': 'error',
    'no-dupe-keys': 'error', 'no-unreachable': 'error', 'no-self-assign': 'error', 'no-fallthrough': 'error',
    'no-use-before-define': ['error', { functions: false, variables: false }], 'prefer-const': ['error', { destructuring: 'all' }],
    'eqeqeq': ['error', 'always', { null: 'ignore' }], 'require-await': 'error',
  },
}];
