# TypeScript

Import `rulesets/typescript` in repositories with tracked `*.ts` or `*.tsx` files.
Formatting and suppression detection run at `pre-commit`, `pre-push` and `check`. The stack,
lint, type and unused-code Rules run at `pre-push` and `check`.

```toml
[[imports]]
git = "https://github.com/christianpflugradt/repository-catalog.git"
path = "rulesets/typescript"
ref = "<FULL_REVIEWED_COMMIT_SHA>"
```

Include the [bundle's mise tools](mise-tools.md) at the same commit and remove any
local Biome pin or `@biomejs/biome` devDependency. The bundle also pins Knip via
mise's npm backend. Keep Node and npm in the local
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
  lint Rule. Formatting runs in check mode. `typescript-lint` first requires the
  root `biome.jsonc` to match the [shared definition](#shared-biome-definition).
- `typescript-suppressions` examines actual comments for `@ts-ignore`,
  `@ts-expect-error`, `@ts-nocheck`, `biome-ignore` and `eslint-disable`, including
  Biome and ESLint range and line variants. Knip tags `@public`, `@internal`,
  `@alias`, `@beta` and `@lintignore` also fail. Move a justified exception to the
  corresponding configuration or fix the code.
- `typescript-types` finds every tracked `tsconfig.json` and runs the local
  `tsc --showConfig` and `tsc --noEmit --listFiles` from its directory. It compares
  the union of compiler file lists with tracked TypeScript. Add uncovered sources
  to a project's `include` or `files`, including tests and hidden paths if they
  contain tracked TypeScript. JavaScript is linted and formatted. The Rule
  switches off JavaScript type checking.
- `typescript-unused` runs Knip in each npm package with tracked TypeScript at
  `pre-push` and `check`. It finds unused files, exports, types, enum members and
  dependencies, plus imports of unlisted dependencies. The last check overlaps
  with Biome. Both modes must analyze an entry point and tracked source from the
  package.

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

### Lint task: typescript-lint

```sh
git ls-files -z --cached --others --exclude-standard '*.ts' '*.tsx' '*.mts' '*.cts' '*.js' '*.jsx' '*.mjs' '*.cjs' | xargs -0 -r biome lint --config-path=biome.jsonc --vcs-enabled=false --max-diagnostics=none --error-on-warnings
```

Run the `biome` that the ruleset's [mise tools](mise-tools.md) pin, not a copy from
`node_modules`. The files are passed explicitly, including hidden directories, and
`--vcs-enabled=false` keeps `.gitignore` from dropping any of them. The Rule fails on every
diagnostic Biome reports; `--error-on-warnings` makes warnings such as unused suppressions fail
the command as well. Biome info diagnostics cannot occur: the shared definition sets every rule
to `error` or `off`, and local overrides may only switch rules off. See the
[lint task](mise-tools.md#lint-task) for the file selection.

### Lint task: typescript-types

```sh
git ls-files --cached --others --exclude-standard ':(glob)**/tsconfig.json' | {
  status=0
  while IFS= read -r config; do
    (cd "$(dirname "$config")" && npx --no -- tsc --project tsconfig.json --pretty false --noEmit --checkJs false --noCheck false) || status=1
  done
  exit "$status"
}
```

`typescript-types` runs the local `tsc` from the directory of each tracked `tsconfig.json`, with
the project's own options; JavaScript type checking stays off. The Rule also verifies the
[required compiler options](#stack-and-coverage) and, with `--listFiles`, that every tracked source
belongs to a project. The command reports the type errors only. A project with `incremental` or
`composite` writes its build information where it is configured, while the Rule writes it to a
temporary file.

## Migrate to TypeScript 1.1

Update the catalog and mise includes to the new commit together. Run
`mise install` and the repository's setup task. Add a tracked `knip.jsonc`
beside each `package.json` that owns tracked TypeScript. Source beneath a nested
package belongs to that package. Scope the parent package's `entry` and
`project` patterns accordingly.

Run `knip` and `knip --production` from each package directory. The default
run includes tests, development scripts and devDependencies. The production run
found additional exports on homepage and HIITBuddy that survived through tests.
Keep both modes to check development dependencies and detect code reachable only
from tests. Mark custom production entry and project patterns with Knip's `!`
suffix. Keep tests and development-only tooling in the default analysis.

Start with the enabled plugins and add entry points for runtime loading the
plugins cannot infer. Keep `project` broad enough to find orphaned source files.
Knip normally treats entry exports as externally reachable. For application
entry files whose exports have no external callers, consider `includeEntryExports`.
Remove stale exports, files and dependencies first. Use `ignore*` for a verified
false positive, with an individual reason above or beside each entry in JSONC.

```jsonc
{
  "entry": ["src/main.ts!", "test/**/*.test.ts", "scripts/*.mjs"],
  "project": ["src/**/*.ts!", "test/**/*.ts", "scripts/*.mjs"],
  "ignoreIssues": {
    // The deployment loader imports this module by name from an external manifest.
    "src/deployment-hook.ts": ["exports"]
  }
}
```

### Knip trial

The mise-installed Knip 6.50.0 resolved Vite, Vitest and the dependencies in the
packages' own `node_modules`. This version does not require the project's
TypeScript package as a peer dependency.

| Package | Entry points and plugin configuration |
| --- | --- |
| homepage (`a2efdbb`) | Vite discovers the HTML routes and Vitest reads `vitest.config.ts`. Mark the route HTML as production and exclude `src/**/*.test.ts` from production project patterns. Include `scripts/check-pwa-build.mjs` and `scripts/check-maintainability.mjs` in the default analysis. Keep `api/` outside the root project. |
| homepage `api/` (`a2efdbb`) | Use `src/server.ts` and the separately invoked `src/create-user.ts` as production entries. The tsx plugin follows the test command. Include `scripts/copy-build-assets.mjs` in the default analysis. |
| HIITBuddy (`a90b2bb`) | Use `src/main.ts` and `scripts/serve.mjs` as production entries. Include `test/*.test.mjs` and the other `scripts/*.mjs` in the default analysis. Map `../dist/*` to `./src/*` in Knip's `paths` so tests that import build output count as usage of the source. |

No ignore entry was shared across the trial packages. Explicit entry points and
HIITBuddy's source mapping resolved coverage gaps without ignoring their files
or dependencies.

On the local trial machine, all four homepage analyses (root and API, both
modes) took 3.7–4.5 seconds per Rule invocation across three runs with
dependencies installed.

## Shared Biome definition

[`rules/checks/typescript-lint/biome.jsonc`](../rules/checks/typescript-lint/biome.jsonc) is the
one lint and format definition for every repository that imports this ruleset. Biome must find its
configuration in the repository root: editors read it there, and rules that inspect the project
resolve `package.json` from it. Copy the file to the root as `biome.jsonc` at the commit of the
ruleset import. `typescript-lint` compares the copy with the definition of that commit and names
each setting that differs, so a moved pin shows what to copy again.

The definition sets `preset` to `none` and gives every stable Biome rule a state:

- A rule is on when it finds bugs, useless code or likely mistakes, when it keeps one spelling
  where the choice costs nothing, or when it bounds size and nesting. The comment at the top of
  each group gives that reason.
- A rule is off when it is a matter of taste, when a trial produced mostly false alarms, when
  another tool does the job, or when it targets a language or framework outside the stack. The
  comment above it gives the reason.
- Nursery rules are unstable and stay off, except the three that check Promise handling.

A rule that most files would have to opt out of is switched off for everyone instead of excepted
per file. With `preset: "all"` and no exceptions, the four repositories that use the ruleset had
about 21,000 findings in 1,004 sources; with this definition and no file exceptions they have 336,
each a refactoring task.

### Limits

| Limit | Value | Applies to |
| --- | --- | --- |
| Lines per file, without blank lines | 1,000 | Sources outside tests |
| Lines per function, without blank lines | 100 | Sources outside tests |
| Cognitive complexity per function | 20 | All sources |
| Parameters per function | 5 | All sources |

The limits are the same in every repository and are not tuned per file. Code above a limit is
refactored when a repository adopts the definition. There is no list of existing violations.

### Roles and local exceptions

The definition ends with three `overrides` for roles that exist in every repository: tests
(`*.test.*`, `*.spec.*`, `test/`, `tests/`), tool configuration files (`*.config.*`), and
`scripts/` and `tools/`. Each relaxes a few rules for the reason in its comment.

A repository may append at most three overrides of its own after them, for cases the shared
roles cannot cover, such as generated code that is checked in. A local override

- holds only `includes` and `linter.rules`,
- names at most three patterns, so it describes a role and not a list of files,
- only sets individual rules to `"off"`, never a level or options, and
- carries its reason in a comment above or beside `includes`.

```jsonc
  "overrides": [
    // ... the three shared overrides, unchanged ...
    {
      // The OpenAPI generator owns this code; nobody edits it by hand.
      "includes": ["src/generated/**"],
      "linter": { "rules": { "style": { "useNamingConvention": "off" } } }
    }
  ]
```

A top-level `files` section is the only other local part, for example to keep data files away
from Biome. Its `includes` needs a reason too, and every tracked source must stay in scope. Any
other difference fails, including `$schema` and `extends`. When a finding looks wrong in more than
one repository, change the shared definition and its reason instead of adding an exception.

The formatting settings are two-space indentation, single quotes and semicolons only where
required. JSX attributes use Biome's default double quotes. Run `biome format --write` on the
tracked sources for the adoption commit.

### Biome updates

Because the definition lists rules explicitly, a rule that a new Biome version adds is off until
it is decided, and no update fails consumers through new rules. In this repository the local
`biome-rule-decisions` Check compares the definition with the stable rules of the pinned Biome.
It fails the update of the pin and names every rule that is new or no longer exists. Decide the
rule in the definition, with its reason, in the same change.

## Migrate to TypeScript 2.0

Replace the root `biome.jsonc` with the shared definition and move the ruleset and mise pins to
the same commit. Drop every former override; keep one only if it meets the conditions for local
exceptions. Then fix the findings. Most former exceptions belonged to rules that are now off
(`noSecrets`, `noUnnecessaryConditions`, `noAwaitInLoops`, `noBitwiseOperators`) or to limits that
are now shared. Expect work on nested ternaries, shadowed variables
and functions above the limits.
