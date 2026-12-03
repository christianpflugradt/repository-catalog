# ast-grep rules

[ast-grep](https://ast-grep.github.io) closes the gaps that the linters of the ecosystem
rulesets leave. It matches syntax patterns, so every pattern is bound to one language and
its Rules live in the ecosystem ruleset, next to the linter they complement. The matrix
records which gaps are known and which have a Rule.

## Scope

A gap belongs here only when all of the following hold:

- No linter of the ecosystem baseline covers it, or covers it only partly. What a linter
  checks completely, for example complexity, swallowed errors and `unwrap`, is not listed.
- Detecting it needs syntax and nothing more. Language-independent analysis, such as
  duplicate code, is a Rule of repository conventions. Unused code and mutation testing
  have their own tools.
- A trial run on all repositories of the ecosystem produced few false alarms. The owner
  reads the result before a Rule is written. Patterns without that evidence stay `open`.

## Principles

Each ast-grep Rule follows the rest of the catalog:

- It finds its files itself from `git ls-files` and passes them to the tool explicitly.
  A run that analysed fewer files than expected is an ERROR, as are a
  missing tool and an invalid configuration. It never passes silently.
- There are no inline exceptions. Inline directives such as `ast-grep-ignore` fail the
  ecosystem's `<language>-suppressions` Rule. The only way to deviate is an entry in an
  exceptions file with the reason as a comment. The Rule validates the entries, so a
  path that does not exist, a wildcard or an entry that no longer matches fails.
- The `rule.yaml` of each Rule names its intent from the matrix and links to its anchor.

## Matrix

`open` is a known gap without a Rule yet. `Rule` names the ast-grep Rule that closes it.
`linter` names the lint that covers the intent. The cell notes any known gap in that
coverage. `rejected` means the trial did not justify adding a Rule. `–` means the intent
does not apply.

| Intent | Python | Rust | TypeScript | Kotlin | Shell |
| --- | --- | --- | --- | --- | --- |
| [Skipped tests](#skipped-tests) | Rule: `python-skipped-tests` | Rule: `rust-skipped-tests` | linter: Biome `noSkippedTests` (`.todo` open) | Rule: `kotlin-skipped-tests` | – |
| [Tests without assertions](#tests-without-assertions) | Rule: `python-tests-without-assertions` | Rule: `rust-tests-without-assertions` | linter: Biome `useExpect` (tautology pattern rejected) | rejected | – |
| [Commented-out code](#commented-out-code) | linter: Ruff `ERA001` | rejected | rejected | rejected | open |
| [Silent fallbacks](#silent-fallbacks) | rejected | rejected | rejected | rejected | – |
| [Type assertion chains](#type-assertion-chains) | – | – | rejected | – | – |

The linter cells come from the ecosystem baselines. Confirm a cell against the baseline
before relying on it, and update the row when a Rule or a baseline changes.

## Exceptions file

A Rule that reports tests reads `.please/exceptions/<rule>.txt`. Each line is
`path::name  # reason` for a tracked file and a function, method or class in it. Blank
lines and comment-only lines are ignored. A line without a reason, with a wildcard,
with an untracked path or without a matching finding fails the Rule.

## Intents

### Skipped tests

A test that is marked ignored, disabled or skipped still counts as present while it checks
nothing: Rust `#[ignore]`, Kotlin `@Disabled` and `@Ignore`, Python `pytest.mark.skip`,
`skipif` and `unittest.skip`. A skip that the Rule reports and that must stay
gets a reasoned entry in the exceptions file. Rust: `rust-skipped-tests`; Clippy's `ignore_without_reason`
already reports the bare `#[ignore]`.

Kotlin: `kotlin-skipped-tests` reports JUnit and `kotlin.test` skip annotations on test
functions and classes. The trial found no skips in 410 tracked files in two repositories.

Python: `python-skipped-tests` reports unconditional decorators and literal disabling
conditions. The initial scan found five conditional skips for legitimate platform or tool
prerequisites. All five pass the narrower pattern.

TypeScript: Biome 2.6.9 `noSkippedTests` reports `.skip` and `.fixme`. Calls to
`test.todo` and `it.todo` remain an open gap. The baseline also reports focused
tests through `noFocusedTests`.

### Tests without assertions

A test that runs code and asserts nothing passes whatever the code does. Baseline linters
cover some placeholders, such as empty Kotlin function bodies. A pattern finds a test
function without an assertion, `verify`,
`expect` or `check` call, and so reports tests that assert through helpers under other
names. The trial decides how many of those it produces.

Rust: `rust-tests-without-assertions` accepts an `assert*!`, `panic!` or `unreachable!`, a call
whose name contains `assert`, `expect`, `verify`, `check` or `ensure` or starts with `unwrap`,
`#[should_panic]` and a `Result` return. Counting `unwrap` and `expect` matters: without them
nine of fourteen findings were false alarms. `assert!(true)` is reported by Clippy's
`assertions_on_constants` and needs no pattern.

Python: `python-tests-without-assertions` reports bodies that consist solely of a placeholder
or an always-true assertion. The broader pattern reported 64 cases, including 59 false alarms
from helper assertions and definitions outside test discovery. The narrower pattern found
no violations in the trial and caught every placeholder in the offline fixtures.

Kotlin: rejected. The name heuristic reported three valid tests whose assertion was
that a boundary input raises no exception. The trial found no tautological assertions.

TypeScript: Biome `useExpect` covers missing assertions. The trial's name heuristic
flagged three valid tests that assert through helpers beginning with `check`. The two
literal tautologies were confined to one repository and did not justify a separate Rule.

### Commented-out code

Code that was commented out instead of deleted stays in the history anyway. Ruff covers
Python. For the other languages a pattern can only recognise it by its shape, which makes
it the least precise intent.

Rust: rejected. The seven repositories hold no commented-out code; every hit of the keyword
and terminator heuristic was prose.

Kotlin: rejected. The keyword and terminator heuristic found no examples in either
repository to establish its accuracy on real code.

TypeScript: rejected. The heuristic found no examples in the five repositories and
matched prose in a test fixture.

### Silent fallbacks

A default value that replaces an error hides it: Rust `unwrap_or_default` on a `Result`,
a `catch` that returns `null` or an empty collection, a Python `except` that returns
`None`. Many such uses are deliberate, so this intent needs a trial before it can become
a Rule.

Rust: rejected. 148 findings held no certain defect and about 140 legitimate uses, because a
syntax pattern cannot tell an `Option` default from a swallowed `Result`.

Python: rejected. All 17 returns were intentional, and the pattern could not determine
whether returning a default violated the caller's contract.

Kotlin: rejected. All 16 findings were deliberate fallbacks or defaults for absent values.
Detekt already reports swallowed exceptions in qualifying `catch` blocks.

TypeScript: rejected. The sample of 24 out of 96 findings contained only deliberate
fallbacks and defaults for missing values. Biome `noEmptyBlockStatements` reports
empty `catch` blocks without comments. Local overrides disable it and
`noNestedTernary` for selected paths in two repositories and `useAwait` for selected
tests in one repository.

### Type assertion chains

TypeScript: rejected. The trial found 39 `as unknown as T` chains and none with a
different intermediate type. One cast was redundant. The other 38 supported DOM or API
compatibility and test fixtures. Biome can report the chains through the opt-in nursery
lint `noUnsafeTypeAssertion`, which also reports single assertions other than `as const`.

## Mechanism

Verified with ast-grep 0.51.3 on the Rust pilot (seven repositories, 224 files, 924 tests):

- A rule on `kind: source_file` matches once per parsed file, even a file with syntax errors, so
  the matches must equal the file list. A rule on `kind: ERROR` reports unparsable code.
- Files in hidden directories are analysed when passed explicitly; walking a directory skips them.
- `ast-grep-ignore` comments suppress rules, also `ERROR`, and cannot be switched off. The
  ecosystem's `<language>-suppressions` Rule has to forbid them.
- Findings of default severity exit 0. A missing file prints an error and exits 0, as does a
  file that does not parse. A Rule therefore checks existence, the root count and `ERROR` itself.
- `ast-grep scan --inline-rules` takes several rules separated by `---` and `--json=stream`
  prints one match per line with `ruleId`, `file`, `range` and captured `metaVariables`.
- `ast-grep test` runs offline.

The Kotlin trial used ast-grep 0.51.3 on 410 tracked `*.kt` and `*.kts` files. It
returned one `source_file` match per file. Explicit hidden paths and the effect of
`ast-grep-ignore` on diagnostics and parser errors were verified on synthetic files.

The Python trial used the same ast-grep release on 290 tracked paths in 18 repositories.
It returned one `module` match per nonempty file and skipped ten zero-byte files. The
Python Rules verify that count per batch and parse nonempty files with the local Python
interpreter as well, because ast-grep's `ERROR` node can miss syntax errors such as a
missing closing delimiter.

The TypeScript trial used ast-grep 0.51.3 on 654 tracked `*.ts`, `*.tsx`, `*.js` and
`*.mjs` paths across five repositories. Each path produced one `program` match, including
six paths in hidden directories. A synthetic TSX file confirmed the same root kind and
that `ast-grep-ignore` suppresses findings. A zero-byte fixture produced no root match.
The scanner reported two parser errors in one file at valid TypeScript `import()` types.

## Not covered here

Comments that repeat the code, generic names and statistics such as comment density have
no syntactic signature. A pattern for them produces exceptions instead of findings, so
they are not checked.
