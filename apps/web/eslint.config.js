import js from '@eslint/js'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import globals from 'globals'
import tseslint from 'typescript-eslint'

export default tseslint.config(
  { ignores: ['dist', 'openapi.json', 'src/api/schema.d.ts'] },
  {
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    files: ['**/*.{ts,tsx}'],
    languageOptions: {
      ecmaVersion: 2022,
      globals: globals.browser,
    },
    plugins: {
      'react-hooks': reactHooks,
      'react-refresh': reactRefresh,
    },
    rules: {
      ...reactHooks.configs.recommended.rules,
      'react-refresh/only-export-components': ['warn', { allowConstantExport: true }],
      '@typescript-eslint/consistent-type-imports': 'error',
    },
  },
  {
    // The router file owns route components and the router object by design.
    files: ['src/router.tsx'],
    rules: { 'react-refresh/only-export-components': 'off' },
  },
  /*
   * Import boundaries, layer by layer (ADR-0060). The direction is one-way: a screen may
   * compose anything, a primitive may not reach into a screen, and `lib` knows nothing about
   * React, the network or the interface. Type-only imports are allowed below the layer that
   * owns the type: `import type` adds no runtime edge and keeps the direction honest.
   */
  {
    files: ['src/lib/**/*.{ts,tsx}'],
    rules: {
      '@typescript-eslint/no-restricted-imports': [
        'error',
        {
          patterns: [
            {
              group: ['react', 'react-dom', 'react/*', 'react-dom/*'],
              message: 'lib is the pure layer: a hook belongs in src/hooks.',
              allowTypeImports: true,
            },
            {
              group: ['@/api/*', '@/components/*', '@/hooks/*', '@/routes/*', '@/features/*'],
              message: 'lib is the pure layer: it may not know about the network or the UI.',
              allowTypeImports: true,
            },
          ],
        },
      ],
    },
  },
  {
    files: ['src/api/**/*.{ts,tsx}'],
    rules: {
      '@typescript-eslint/no-restricted-imports': [
        'error',
        {
          patterns: [
            {
              group: ['@/components/*', '@/hooks/*', '@/routes/*', '@/features/*'],
              message: 'the API layer serves the UI; it does not render it.',
              allowTypeImports: true,
            },
          ],
        },
      ],
    },
  },
  {
    files: ['src/hooks/**/*.{ts,tsx}'],
    rules: {
      '@typescript-eslint/no-restricted-imports': [
        'error',
        {
          patterns: [
            {
              group: ['@/components/*', '@/routes/*', '@/features/*'],
              message: 'a shared hook is below the interface: it may not import a screen.',
              allowTypeImports: true,
            },
          ],
        },
      ],
    },
  },
  {
    files: ['src/components/**/*.{ts,tsx}'],
    rules: {
      '@typescript-eslint/no-restricted-imports': [
        'error',
        {
          patterns: [
            {
              group: ['@/routes/*', '@/features/*'],
              message: 'a component is composed by a screen; it does not compose one.',
              allowTypeImports: true,
            },
          ],
        },
      ],
    },
  },
  {
    files: ['src/features/**/*.{ts,tsx}'],
    rules: {
      '@typescript-eslint/no-restricted-imports': [
        'error',
        {
          patterns: [
            {
              group: ['@/routes/*'],
              message: 'a feature is composed by a route; it does not know the route tree.',
              allowTypeImports: true,
            },
          ],
        },
      ],
    },
  },
)
