import js from '@eslint/js'
import pluginVue from 'eslint-plugin-vue'
import skipFormatting from '@vue/eslint-config-prettier/skip-formatting'
import globals from 'globals'

export default [
  {
    ignores: [
      'node_modules/**',
      'dist/**',
      'coverage/**',
      'test-results/**',
      'playwright-report/**',
      'blob-report/**',
      'playwright/**'
    ]
  },
  js.configs.recommended,
  ...pluginVue.configs['flat/essential'],
  skipFormatting,
  {
    languageOptions: {
      ecmaVersion: 'latest',
      globals: {
        ...globals.browser,
        ...globals.node
      }
    },
    rules: {
      // `catch {}` around best-effort calls (localStorage, clipboard) is fine.
      'no-empty': ['error', { allowEmptyCatch: true }],
      'no-unused-vars': [
        'error',
        {
          // Underscore prefix marks intentionally unused bindings, and rest
          // destructuring is allowed to strip fields (`{ omitted, ...rest }`).
          argsIgnorePattern: '^_',
          varsIgnorePattern: '^_',
          ignoreRestSiblings: true
        }
      ],
      // Route-level views are addressed by path, not tag name.
      'vue/multi-word-component-names': ['error', { ignores: ['Dashboard'] }],
      // v-html renders a string as markup, so a user-written value in it is
      // markup injection. The one use is the help popover, whose messages are
      // the app's own text plus the docs snippets; a name in one is escaped
      // (escapeHtml in src/lib/utils.js). Any new use needs the same review.
      'vue/no-v-html': 'error'
    }
  }
]
