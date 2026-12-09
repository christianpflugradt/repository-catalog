# Working on the repository catalog

## Policy boundaries

- Read the boundaries of Please Behave in
  [DEC-0001](https://github.com/please-behave/why/blob/main/why/decisions/DEC-0001.yaml)
  of the central Why repository before adding or changing a Rule or bundle.
- Bundles use only the built-in execution points (`pre-commit`, `commit-msg`,
  `pre-push`, `check`) and never declare custom points. `release` is the only custom
  point; consumers declare it for their own rules.
- Group rulesets by shared repository attributes and execution points. Extend an
  existing bundle when both match; do not create one ruleset per check.
- Repository conventions apply to every repo: public/private, software,
  documentation or personal coaching. Conventional Commits, the `AGENTS.md`
  size limit and local Rules that call tools directly, without mise tasks, belong here. Keep this baseline lightweight: it runs at `pre-commit`
  and `check`, with commit rules at `commit-msg`, duplicate code at `pre-push` and
  `check`, and rule versions at `pre-commit`, `pre-push` and `check`. It works through Git hooks without requiring CI.
- Open-source software adds approved licenses and the shared CI and Statistics workflow
  checks. A license check alone does not justify a separate ruleset.
- Dependency-vulnerability evaluation is not a Please Behave concern. The Security bundle only
  verifies that a standardized audit workflow exists; scanners, reports and thresholds stay local.
- Releasable open-source software adds the Semantic Release baseline.
- The Why ruleset lives in [why-first/why-rules](https://github.com/why-first/why-rules); do not add Why checks here.
- Admit a Rule only with a strong argument. A Rule that merely passes one command to local
  tooling, such as a formatter or linter in check mode, stays local to each repository. Rules
  backed by local scripts that may drift between repositories are decided individually.
- Language ecosystems are standardized, because the repositories are personal projects: each
  language has one stack (Gradle Kotlin DSL for [Kotlin](docs/kotlin.md), [`pyproject.toml` with uv for Python](docs/python.md),
  npm with [Biome for TypeScript](docs/typescript.md), Cargo with [Clippy for Rust](docs/rust.md),
  POSIX `sh` with [ShellCheck and shfmt for shell scripts](docs/shell.md)).
  An ecosystem ruleset ships pinned tools in its `mise.toml` (ktlint and detekt stay as Gradle
  plugins in each Kotlin repository's build, see `docs/kotlin.md`) and Rules that verify
  the stack, the single linter configuration per tool, the
  linter and the type checker. Such a Rule does more than pass a command: it fails when the
  language is absent, the stack deviates, or a tool or configuration is missing, and never skips
  silently. Only repositories that use the language import its ruleset.
- Linting has no exceptions in code. Inline suppressions (`noqa`, `type: ignore` and the like) fail
  a Rule of their own, `<language>-suppressions`, apart from the lint Rule; the only way to deviate
  is an ignore entry in the repository's one configuration file for the tool, with the reason as a
  comment. Do not check in repository conventions that a repository imports a ruleset.
- ast-grep complements a linter only where the linter leaves a gap. Record the gap in the matrix of
  [docs/ast-grep.md](docs/ast-grep.md) and admit a Rule after a trial run on all repositories of the
  ecosystem with few false alarms; never repeat what a linter covers.
- This is maintainer advice for this catalog, not a requirement of Please Behave, which
  supports any setup.
- Separate domains sparingly. Security is an intentional independent bundle for
  visibility; discuss other new boundaries before introducing them.
- These are additive policy responsibilities. README distinguishes implemented
  checks from future requirements; do not silently implement the latter.

## Structure and implementation

- Put sets at `rulesets/<bundle>/ruleset.toml`. Bundles follow repository attributes,
  not execution points; their `run_at` values are declared in the set. Each set defines
  one declarative bundle with repository-relative Rule paths.
- Keep Rule-specific code, prompts and reference data with `rule.toml` under
  `rules/checks/` or `rules/reviews/`. Each Rule is self-contained: there is no shared
  scripts directory, and duplicating a small helper across Rules is preferred over
  sharing code between them. Keep adapter profiles and adapters together under
  `adapters/<id>/`.
- Put shared mise task groups at `mise-tasks/<group>/`, one self-contained executable file per task
  with `#MISE` headers; consumers include a group pinned to a commit SHA. See `docs/mise-tasks.md`.
- Put the tools a ruleset's Rules run in `rulesets/<bundle>/mise.toml`; consumers include it pinned to the
  same commit SHA as the ruleset import. See `docs/mise-tools.md`.
- Keep the catalog and setup in README and detailed usage in `docs/`.
- Add offline unit tests only for a Rule script or adapter complex enough to
  justify them. Keep each suite next to the code it tests, as `test_*.py` in the
  Rule or adapter directory, and limited to that one Rule or adapter. Do not write tests that span several Rules or
  rulesets, import integrations, or definitions, names and descriptions; validate
  those through review.
- Keep every Rule small enough for a maintainer to read and change in one sitting.
  Do not add speculative options, layers or configuration to a Rule; if a script
  grows complex, simplify the Rule or narrow what it checks before adding more code
  or tests, and discuss unavoidable complexity first.
- Commands run in the consumer root. Resolve imported resources explicitly;
  never modify the immutable source cache or install dependencies during checks.
- Preserve PASS/FAIL/ERROR distinctions. FAIL (exit 1) is only a verdict about the
  checked subject; every crash, missing helper or tooling problem must exit 2
  through a catch-all guard around the entry point. Adapter, tooling and evidence failures
  must not become PASS. Keep credentials and private diagnostics out of output.

## Changes and compatibility

- Before moving public import paths, verify affected consumers use reviewed full commit pins. Old commits preserve their old layouts. Migrate consumers only when explicitly requested; do not add duplicate compatibility bundles.
