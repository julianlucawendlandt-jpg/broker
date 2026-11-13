// Lint rules, including the architecture of spec section 3 (SB-01 to SB-03).
import js from '@eslint/js';
import prettier from 'eslint-config-prettier';
import boundaries from 'eslint-plugin-boundaries';
import reactHooks from 'eslint-plugin-react-hooks';
import { defineConfig } from 'eslint/config';
import globals from 'globals';
import tseslint from 'typescript-eslint';

// One element type per layer. `port` is the AnalysisService interface, its DTO types and its
// error type: the only part of src/api the view may know.
const ELEMENTS = [
  { type: 'generated', pattern: 'src/api/generated/**', mode: 'full' },
  { type: 'port', pattern: ['src/api/service.ts', 'src/api/problem.ts'], mode: 'full' },
  { type: 'adapter', pattern: ['src/api/http-service.ts', 'src/api/events.ts'], mode: 'full' },
  { type: 'domain', pattern: 'src/domain/**', mode: 'full' },
  { type: 'ui', pattern: 'src/ui/**', mode: 'full' },
  { type: 'state', pattern: 'src/state/**', mode: 'full' },
  { type: 'screens', pattern: 'src/screens/**', mode: 'full' },
  { type: 'app', pattern: 'src/**', mode: 'full' },
];

// Who may import whom (spec section 3). Type-only imports of the port are allowed wherever
// DTO types are needed; runtime imports of src/api only where the table allows them.
const LAYERS = [
  { from: 'generated', allow: ['generated'] },
  { from: 'port', allow: ['port', 'generated'] },
  { from: 'adapter', allow: ['adapter', 'port', 'generated'] },
  { from: 'domain', allow: ['domain'] },
  { from: 'domain', allow: ['port'], importKind: 'type' },
  { from: 'ui', allow: ['ui', 'domain'] },
  { from: 'ui', allow: ['port'], importKind: 'type' },
  { from: 'state', allow: ['state', 'domain', 'port'] },
  { from: 'screens', allow: ['screens', 'state', 'ui', 'domain'] },
  { from: 'screens', allow: ['port'], importKind: 'type' },
  { from: 'app', allow: ['*'] },
];

// Libraries a layer must not use: the domain is pure; only `state` talks to the query cache.
const LIBRARIES = [
  {
    from: 'domain',
    disallow: [
      'react',
      'react-dom',
      'react-router',
      '@tanstack/*',
      'vega',
      'vega-embed',
      'react-vega',
    ],
  },
  { from: 'ui', disallow: ['@tanstack/react-query', 'react-router'] },
];

export const architecture = {
  files: ['src/**/*.{ts,tsx}'],
  plugins: { boundaries },
  settings: {
    'boundaries/elements': ELEMENTS,
    'boundaries/include': ['src/**/*'],
    'import/resolver': { node: { extensions: ['.ts', '.tsx', '.js'] } },
  },
  rules: {
    'boundaries/element-types': ['error', { default: 'disallow', rules: LAYERS }],
    'boundaries/external': ['error', { default: 'allow', rules: LIBRARIES }],
  },
};

// SB-02: cache keys and the service instance are reached only through src/state's hooks.
export const stateOnly = {
  files: ['src/**/*.{ts,tsx}'],
  ignores: ['src/state/**'],
  rules: {
    'no-restricted-imports': [
      'error',
      {
        paths: [
          {
            name: '@tanstack/react-query',
            importNames: ['useQueryClient', 'QueryClient', 'useQuery', 'useMutation'],
            message: 'Use the hooks of src/state (SB-02).',
          },
        ],
        patterns: [
          {
            regex: '(^|/)state/context$',
            message: 'Use the hooks of src/state; only src/app mounts ServiceProvider (SB-02).',
          },
        ],
      },
    ],
  },
};

export default defineConfig(
  {
    ignores: [
      'dist/',
      'coverage/',
      'playwright-report/',
      'test-results/',
      'src/api/generated/',
      'test/fixtures/',
    ],
  },
  js.configs.recommended,
  tseslint.configs.recommendedTypeChecked,
  {
    languageOptions: {
      parserOptions: {
        projectService: { allowDefaultProject: ['*.js', 'scripts/*.mjs'] },
        tsconfigRootDir: import.meta.dirname,
      },
      globals: { ...globals.browser, ...globals.node },
    },
    rules: {
      '@typescript-eslint/no-explicit-any': 'error',
      '@typescript-eslint/consistent-type-imports': 'error',
      '@typescript-eslint/no-unused-vars': [
        'error',
        { argsIgnorePattern: '^_', varsIgnorePattern: '^_' },
      ],
    },
  },
  {
    // Plain JavaScript (scripts, configs) has no types to check against.
    files: ['**/*.{js,mjs}'],
    extends: [tseslint.configs.disableTypeChecked],
  },
  {
    // A fake's methods are async so that what they throw arrives as a rejection, as over HTTP.
    files: ['test/**'],
    rules: { '@typescript-eslint/require-await': 'off' },
  },
  {
    files: ['**/*.{ts,tsx}'],
    plugins: { 'react-hooks': reactHooks },
    rules: reactHooks.configs.recommended.rules,
  },
  architecture,
  stateOnly,
  {
    // src/app mounts the provider; it is the composition root (spec section 3).
    files: ['src/app/**'],
    rules: { 'no-restricted-imports': 'off' },
  },
  prettier,
);
