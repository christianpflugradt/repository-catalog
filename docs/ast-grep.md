# ast-grep rules

[ast-grep](https://ast-grep.github.io) closes the gaps that the linters of the ecosystem
rulesets leave. It matches syntax patterns, so every pattern is bound to one language and
its Rules live in the ecosystem ruleset, next to the linter they complement. No Rule
exists yet; the matrix records which gaps are known.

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

`open` is a known gap without a Rule yet. `linter` names the rule that closes the gap, so
no ast-grep Rule is needed. `–` means the intent does not apply.

| Intent | Python | Rust | TypeScript | Kotlin | Shell |
| --- | --- | --- | --- | --- | --- |
| [Skipped tests](#skipped-tests) | open | open | linter: Biome `noSkippedTests` | open | – |
| [Tests without assertions](#tests-without-assertions) | open | open | open | open | – |
| [Commented-out code](#commented-out-code) | linter: Ruff `ERA001` | open | open | open | open |
| [Silent fallbacks](#silent-fallbacks) | open | open | open | open | – |
| [Type assertion chains](#type-assertion-chains) | – | – | open | – | – |

The linter cells come from the ecosystem baselines. Confirm a cell against the baseline
before relying on it, and update the row when a Rule or a baseline changes.

## Intents

### Skipped tests

A test that is marked ignored, disabled or skipped still counts as present while it checks
nothing: Rust `#[ignore]`, Kotlin `@Disabled` and `@Ignore`, Python `pytest.mark.skip`,
`skipif`, `xfail` and `unittest.skip`. A test that must stay skipped becomes an entry in
the exceptions file with its reason.

### Tests without assertions

A test that runs code and asserts nothing passes whatever the code does. No linter of the
baselines detects it. A pattern finds a test function without an assertion, `verify`,
`expect` or `check` call, and so reports tests that assert through helpers under other
names. The trial decides how many of those it produces.

### Commented-out code

Code that was commented out instead of deleted stays in the history anyway. Ruff covers
Python. For the other languages a pattern can only recognise it by its shape, which makes
it the least precise intent.

### Silent fallbacks

A default value that replaces an error hides it: Rust `unwrap_or_default` on a `Result`,
a `catch` that returns `null` or an empty collection, a Python `except` that returns
`None`. Many such uses are deliberate, so this intent needs a trial before it can become
a Rule.

### Type assertion chains

`as unknown as T` in TypeScript discards the type checker. Biome covers `any`, but not
this chain.

## Not covered here

Comments that repeat the code, generic names and statistics such as comment density have
no syntactic signature. A pattern for them produces exceptions instead of findings, so
they are not checked.
