# TypeScript

Import `rulesets/typescript` in repositories with tracked `*.ts` or `*.tsx` files.
Formatting runs at `pre-commit`, `pre-push` and `check`. The stack, lint,
suppression and type Rules run at `pre-push` and `check`.

```toml
[[imports]]
git = "https://github.com/christianpflugradt/repository-catalog.git"
path = "rulesets/typescript"
ref = "<FULL_REVIEWED_COMMIT_SHA>"
```

Include the [bundle's mise tools](mise-tools.md) at the same commit and remove any
local Biome pin or `@biomejs/biome` devDependency. Keep Node and npm in the local
toolchain and TypeScript in the package dependencies. Run `mise install`,
`mise run setup` and `please sync --yes`. The repository's setup task runs
`npm ci` for its packages. A missing tool or dependency installation is an ERROR.
The Rules never install dependencies.

## Stack and coverage

- `typescript-stack` requires a tracked `package-lock.json` beside each tracked
  `package.json`. Yarn, pnpm and Bun lockfiles, `.yarnrc*`, and conventional
  ESLint and Prettier configuration files fail.
- `typescript-lint` and `typescript-format` pass all tracked `.ts`, `.tsx`, `.mts`,
  `.cts`, `.js`, `.jsx`, `.mjs` and `.cjs` files to Biome explicitly, including
  hidden directories such as `.github/scripts/`. Biome must report processing
  the full file count without skips. All reported lint severities fail the
  lint Rule. Formatting runs in check mode.
- `typescript-suppressions` examines actual comments for `@ts-ignore`,
  `@ts-expect-error`, `@ts-nocheck`, `biome-ignore` and `eslint-disable`, including
  Biome and ESLint range and line variants. Move a justified exception to
  the configuration or fix the code.
- `typescript-types` finds every tracked `tsconfig.json` and runs the local
  `tsc --showConfig` and `tsc --noEmit --listFiles` from its directory. It compares
  the union of compiler file lists with tracked TypeScript. Add uncovered sources
  to a project's `include` or `files`, including tests and hidden paths if they
  contain tracked TypeScript. JavaScript is linted and formatted. The Rule
  switches off JavaScript type checking.

Use these resolved compiler options. Set them in each project or a base
configuration it extends. `skipLibCheck` is allowed for third-party declarations.

```json
{
  "compilerOptions": {
    "strict": true,
    "noUncheckedIndexedAccess": true,
    "exactOptionalPropertyTypes": true,
    "noImplicitOverride": true,
    "noImplicitReturns": true,
    "noFallthroughCasesInSwitch": true,
    "noUnusedLocals": true,
    "noUnusedParameters": true,
    "verbatimModuleSyntax": true
  }
}
```

## Biome blueprint

Copy this into the repository's only Biome configuration, `biome.jsonc` at
the root. Omitting `$schema` keeps the config independent of Biome patch
updates. Put each `"off"` setting on its own line with a reason beside or
immediately above it. A repository-specific exception can use a documented individual
rule setting under a path-scoped `overrides` entry. Keep every tracked source
in scope. Biome's strictest stable preset is `all`. The two Promise checks
and the check for meaningless void operators are nursery rules and need explicit opt-in.

```jsonc
{
  "formatter": {
    "indentStyle": "space",
    "indentWidth": 2
  },
  "javascript": {
    "formatter": {
      "quoteStyle": "single",
      "semicolons": "asNeeded"
    }
  },
  "linter": {
    "rules": {
      "preset": "all",
      "complexity": {
        // Count code without blank lines while still flagging long handlers and views.
        "noExcessiveLinesPerFunction": {
          "level": "on",
          "options": { "maxLines": 75, "skipBlankLines": true }
        },
        // Explicit void can mark a Promise whose result the caller deliberately discards.
        "noVoid": "off"
      },
      "correctness": {
        // Node.js modules are valid in build tooling and server entry points.
        "noNodejsModules": "off",
        // Node.js entry points can use the global process directly.
        "noProcessGlobal": "off",
        // Each project decides how its resolver and emitted imports handle extensions.
        "useImportExtensions": "off",
        // Enable this framework-specific check in repositories that use Qwik.
        "useQwikValidLexicalScope": "off"
      },
      "performance": {
        // Hoist regexes on hot paths. One-off patterns can stay next to their use.
        "useTopLevelRegex": "off"
      },
      "style": {
        // A named declaration can show its public status with export at its definition.
        "useExportsLast": "off",
        // Domain constants deserve names where the name adds meaning to the number.
        "noMagicNumbers": "off",
        // Node.js entry points read configuration through process.env.
        "noProcessEnv": "off",
        // A short ternary is readable. The nested ternary check still applies.
        "noTernary": "off",
        // Both test() and it() express the same test case in supporting runners.
        "useConsistentTestIt": "off"
      },
      "nursery": {
        "noFloatingPromises": "error",
        "noMeaninglessVoidOperator": "error",
        "noMisusedPromises": "error"
      }
    }
  }
}
```

The formatting settings come from homepage: two-space indentation, single
quotes in JavaScript and TypeScript, and semicolons only where required. JSX
attributes use Biome's default double quotes. Run `biome format --write` on
the tracked sources for the adoption commit.

The initial Biome 2.6.9 trial with `all` and both Promise rules checked 369
tracked sources in homepage (`7525e80`) and 25 in HIITBuddy (`cff6a72`). It
reported 4,420 and 582 diagnostics respectively. For example, `noMagicNumbers` reported 1,248 and
112 findings, `noTernary` 598 and 39, and `useImportExtensions` 646 and 29.
The initial blueprint reduced those totals to 1,549 and 240. A separate fixture verified that the two nursery rules detect a discarded
Promise and a Promise used as a condition, so Biome covers these cases
without another linter.

When an external API prescribes a field name, preserve it in the serialized
object and its type, including synthetic fixtures that represent the same
payload. Scope `useNamingConvention` to the files at that boundary, and allow
only the required spelling or pattern on `objectLiteralProperty` and
`typeProperty`. For example, an API that uses snake_case can match
`[a-z][a-z0-9]*(?:_[a-z0-9]+)+|(.+)`. The capture forwards other names to
Biome's default convention. Local variables keep the default convention.

For every migration, compare its lint findings with this blueprint. Check
whether any new exception applies beyond the current repository. If it does,
update this blueprint with the reason and record the change in the migration.
The homepage migration compared this baseline with HIITBuddy, PumpBuddy and
Please Behave Cockpit. It found repeated diagnostics for one-off regular
expressions and inline named export declarations. The shared configuration
keeps those conventions available and checks functions against 75 lines,
excluding blank lines. It reports meaningless void expressions and leaves
explicit Promise discards available. Use a rejection handler whenever the
async operation can reject and the caller does not await it.
