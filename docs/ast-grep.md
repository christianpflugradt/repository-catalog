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
  A run that analysed none, or fewer than expected, of those files is an ERROR, as are a
  missing tool and an invalid configuration. It never passes silently.
- There are no inline exceptions. Inline directives such as `ast-grep-ignore` fail the
  ecosystem's `<language>-suppressions` Rule. The only way to deviate is an entry in an
  exceptions file with the reason as a comment. The Rule validates the entries, so a
  path that does not exist, a wildcard or an entry that no longer matches fails.
- The `rule.yaml` of each Rule names its intent from the matrix and links to its anchor.

## Matrix

`open` is a known gap without a Rule yet. `Rule` names the ast-grep Rule that closes it.
`linter` names the lint that closes the gap, so no ast-grep Rule is needed. `rejected` means
a trial showed that no pattern separates findings from legitimate code. `–` means the intent
does not apply.

| Intent | Python | Rust | TypeScript | Kotlin | Shell |
| --- | --- | --- | --- | --- | --- |
| [Skipped tests](#skipped-tests) | open | Rule: `rust-skipped-tests` | linter: Biome `noSkippedTests` | open | – |
| [Tests without assertions](#tests-without-assertions) | open | Rule: `rust-tests-without-assertions` | open | open | – |
| [Commented-out code](#commented-out-code) | linter: Ruff `ERA001` | rejected | open | open | open |
| [Silent fallbacks](#silent-fallbacks) | open | rejected | open | open | – |
| [Type assertion chains](#type-assertion-chains) | – | – | open | – | – |

The linter cells come from the ecosystem baselines. Confirm a cell against the baseline
before relying on it, and update the row when a Rule or a baseline changes.

## Exceptions file

A Rule that reports tests reads `.please/exceptions/<rule>.txt`. Each line is
`path::name  # reason` for a tracked file and a function in it; blank lines and lines that
only hold a comment are ignored. A line without a reason, with a wildcard, with a path that
is not tracked or that no longer matches a finding fails the Rule.

## Intents

### Skipped tests

A test that is marked ignored, disabled or skipped still counts as present while it checks
nothing: Rust `#[ignore]`, Kotlin `@Disabled` and `@Ignore`, Python `pytest.mark.skip`,
`skipif`, `xfail` and `unittest.skip`. A test that must stay skipped becomes an entry in
the exceptions file with its reason. Rust: `rust-skipped-tests`; Clippy's `ignore_without_reason`
already reports the bare `#[ignore]`.

### Tests without assertions

A test that runs code and asserts nothing passes whatever the code does. No linter of the
baselines detects it. A pattern finds a test function without an assertion, `verify`,
`expect` or `check` call, and so reports tests that assert through helpers under other
names. The trial decides how many of those it produces.

Rust: `rust-tests-without-assertions` accepts an `assert*!`, `panic!` or `unreachable!`, a call
whose name contains `assert`, `expect`, `verify`, `check` or `ensure` or starts with `unwrap`,
`#[should_panic]` and a `Result` return. Counting `unwrap` and `expect` matters: without them
nine of fourteen findings were false alarms. `assert!(true)` is reported by Clippy's
`assertions_on_constants` and needs no pattern.

### Commented-out code

Code that was commented out instead of deleted stays in the history anyway. Ruff covers
Python. For the other languages a pattern can only recognise it by its shape, which makes
it the least precise intent.

Rust: rejected. The seven repositories hold no commented-out code; every hit of the keyword
and terminator heuristic was prose.

### Silent fallbacks

A default value that replaces an error hides it: Rust `unwrap_or_default` on a `Result`,
a `catch` that returns `null` or an empty collection, a Python `except` that returns
`None`. Many such uses are deliberate, so this intent needs a trial before it can become
a Rule.

Rust: rejected. 148 findings held no certain defect and about 140 legitimate uses, because a
syntax pattern cannot tell an `Option` default from a swallowed `Result`.

### Type assertion chains

`as unknown as T` in TypeScript discards the type checker. Biome covers `any`, but not
this chain.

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

## Not covered here

Comments that repeat the code, generic names and statistics such as comment density have
no syntactic signature. A pattern for them produces exceptions instead of findings, so
they are not checked.
