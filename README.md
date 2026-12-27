# Repository catalog

[![build](https://github.com/christianpflugradt/repository-catalog/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/christianpflugradt/repository-catalog/actions/workflows/ci.yml) [![audit](https://github.com/christianpflugradt/repository-catalog/actions/workflows/dependency-audit.yml/badge.svg?branch=main)](https://github.com/christianpflugradt/repository-catalog/actions/workflows/dependency-audit.yml) [![rules](https://github.com/christianpflugradt/repository-catalog/actions/workflows/update-import-tracking.yml/badge.svg?branch=main)](https://github.com/christianpflugradt/repository-catalog/actions/workflows/update-import-tracking.yml) [![license](https://img.shields.io/badge/license-Unlicense-3949ab.svg)](https://unlicense.org/)

Personal catalog of repository standards maintained by Christian Pflugradt: Please Behave
rulesets, shared workflows, actions, mise tasks and tools, and Renovate presets.
[Please Behave](https://github.com/please-behave/cli) rulesets group requirements
for repositories with common attributes and execution points. Import the bundles
that apply to a repository; each bundle adds to the others.

| Ruleset path | Repository group | Execution points | Current rules |
| --- | --- | --- | --- |
| `rulesets/repository-conventions` | Every repository, public or private, software or otherwise | `pre-commit`, `check`; `commit-msg` for commit rules; duplicate source also at `pre-push` | `AGENTS.md` size limit, EditorConfig baseline, Conventional Commit syntax and advisory header wording, mise governor pin with `format` and `setup` tasks, Renovate baseline, local Rules without mise tasks, workflow syntax with `jactionlint`, rule registration setup, rule and Rule Set version bumps, schema of `rule.yaml` and `ruleset.yaml`, duplicate production source with jscpd |
| `rulesets/open-source-software` | Open-source software | `check`, `pre-push` | Approved license, CI and Statistics workflow structure, GitHub metadata |
| `rulesets/private-repositories` | Private repositories on the free Actions minutes, instead of open-source software | `check`, `pre-push` | CI for pull requests and main, bounded unless it runs on the owner's runner, Renovate rebase policy, private visibility |
| `rulesets/releasable-open-source-software` | Releasable open-source software | `check`, `pre-push` | `release` task, release workflow structure |
| `rulesets/security` | Repositories adopting the security policy | `check`, `pre-push` | Sensitive filenames, secret scanning, pinned workflow actions and Dependency Audit workflow structure |
| `rulesets/python` | Repositories with tracked Python sources | `pre-push`, `check`; also `pre-commit` for formatting, linting and inline suppressions | Python dependency conventions, Ruff lint and format, basedpyright type checking, and ast-grep checks for unconditional skips and placeholder tests |
| `rulesets/kotlin` | Repositories with tracked Kotlin sources | `pre-push`, `check`; also `pre-commit` for formatting and inline suppressions | Gradle Kotlin DSL stack, ktlint format, detekt lint with all rules, no inline suppressions or unlisted skipped tests |
| `rulesets/typescript` | Repositories with tracked TypeScript sources | `pre-push`, `check`; also `pre-commit` for formatting and inline suppressions | npm lockfiles, Biome lint and format, no inline suppressions, strict TypeScript checking, Knip unused-code and dependency analysis |
| `rulesets/shell` | Repositories with tracked shell scripts | `pre-push`, `check`; also `pre-commit` for formatting and inline suppressions | Scripts found by content, POSIX `sh` shebang, ShellCheck with all checks, no inline directives, shfmt as POSIX `sh` |
| `rulesets/rust` | Repositories with tracked Rust sources | `pre-push`, `check`; also `pre-commit` for formatting and inline suppressions | Cargo stack, Clippy baseline, rustfmt defaults, no inline suppressions, unused dependencies, no skipped tests, no tests without assertions |

The ruleset for repositories that document with Why lives in [why-first/why-rules](https://github.com/why-first/why-rules).

Repository conventions stay lightweight and work through Git hooks alone; `check` adds the same checks to CI.
Security is a deliberate domain separation. License checking belongs to the
open-source bundle.

## Principles

The catalog standardizes principles and, per language ecosystem, one stack. It prescribes
no language and places no limit on the artifact a repository produces: a compiled binary,
a JAR, several container images or a deployment all fit. Structure and policy are shared
where there is no legitimate reason to deviate; where there is one, the choice stays local.
Besides a small layer of governance tooling and the glue around a project, the catalog sets the tools of an ecosystem (build tool, linter, type checker) in the
ecosystem's own ruleset, which only repositories that use the language import.
The platform it works on (Please Behave, GitHub, mise, Renovate) is its environment,
not a constraint on what is built.

Goals:

- **Predictability** (no surprises): a repository behaves as one expects, also when
  seen for the first time.
- **Stability** (no drift): what was agreed stays agreed, over time and across
  repositories.
- **Simplicity** (no unnecessary complexity): exactly what is needed and easy to survey.

Means:

- **Consistency**: the same commands, structure and meaning everywhere, defined once
  instead of renegotiated per repository.
- **Frugality**: nothing is introduced without a reason, whether a plugin, a
  permission, a tool or a rule.
- **Reproducibility**: CI/CD that verifies from a neutral environment, as much as
  possible defined as code, and version pinning instead of moving targets.

Two measures qualify the means. Standardize only where there is no legitimate interest
in deviating. And weigh what cannot be undone more heavily than what can, as with
exposing a private repository.

Every Rule and Rule Set states why it exists in a `rule.yaml` or `ruleset.yaml` next to
its definition, following the [rule knowledge schemas](https://github.com/please-behave/cli/tree/main/why/contracts/rule-knowledge).
Each Rule and Rule Set declares an owner-assigned version. The catalog registers those versions
from CI so the cockpit can display the rule details and verify reported results.

## Layout

```text
rulesets/
  <ruleset>/ruleset.toml                   # Policy bundles, grouped logically rather than by execution point
  <ruleset>/ruleset.yaml                   # Why the set exists and which Rules belong to it
rules/checks/<rule>/                       # rule.toml, rule.yaml, implementation and resources
rules/reviews/<rule>/                      # rule.toml, rule.yaml, prompt and resources
adapters/<id>/                           # adapter.toml and adapter
docs/                                     # Policy usage and compatibility details
docs/rationale/                           # Why each shared workflow, action and mise task exists
```

Sets reference Rule directories relative to this repository root. Multiple sets
may reuse a Rule; consumers import adapter profile packages independently. Commands run
in the consumer root: `@rule/` selects the Rule directory, `@source/` this source
repository, and `@adapter/` an independently imported adapter profile directory.
Imported source resources must remain immutable.

## Configuration

Use published Please Behave 0.21.0 or later for revisions with versioned rules. Install dependencies
explicitly; rules and adapter profiles never install tools. Pin each ruleset and adapter profile
import to a reviewed full Git commit, then run `please sync` to validate resources
and confirm managed hook installation. Synchronization does not execute checks or
call adapters. Subsequent execution loads the immutable cached revision offline;
the Gemini operations themselves still require network access.

| Bundle | Required consumer configuration | Tools and credentials |
| --- | --- | --- |
| Repository conventions | `agents-size.max_tokens`; `commit-message.scopes_file`; independent `gemini-flash-lite` and `gemini-flash` adapter profile imports | Python 3.9+ (3.11+ for the mise and registration checks), Git, `jactionlint`, yq v4, ShellCheck (for the workflow analysis) and `GEMINI_API_KEY` for the wording and `AGENTS.md` reviews |
| Open-source software | `license.target`, usually `LICENSE` | Python 3.9+, Git, `yq`; network and optionally `GITHUB_TOKEN` for `github-metadata` at `check` |
| Private repositories | none | Python 3.9+, Git, `yq`; `GITHUB_REPOSITORY` and `GITHUB_TOKEN` for `private-visibility` at `check` |
| Releasable open-source software | none | Python 3.11+, Git |
| Security | `dependency-audit-workflow.dependencies`, `audited` or `none` | Python 3.9+, Git, `yq`, Gitleaks v8 with `gitleaks dir` |
| Python | `.ruff.toml` and `pyrightconfig.json` | Git, Python 3.11+, uv for setup, Ruff, basedpyright, ast-grep |
| Shell | `.shellcheckrc` and the `[*]` section of `.editorconfig` | Git, Python 3.11+, ShellCheck, shfmt |
| Kotlin | `.editorconfig` and `detekt.yml` | Git, Python 3.11+, JDK and `./gradlew` of the repository with the ktlint and detekt Gradle plugins, plus ast-grep from the ruleset |

The Gemini adapters accept adapter protocol version `1` and return it in the
response; no additional adapter call is made for version negotiation.

The wording and `AGENTS.md` quality Reviews are advisory; their FAIL and ERROR results remain visible without
blocking commits. Deterministic checks are blocking. Security and license checks
inspect the working tree at `check` and `HEAD` at `pre-push`, without Git history
or every pushed ref. Technical failures never establish PASS.

See complete import examples, parameters, evidence boundaries and limitations:

- [New repository: files, settings and landing order](docs/new-repository.md)
- [Repository conventions and Gemini](docs/repository-conventions.md)
- [Open-source software and license policy](docs/open-source-software.md)
- [Private repositories and Actions minutes](docs/private-repositories.md)
- [Release task and policy](docs/releases.md)
- [Security and scanner configuration](docs/security.md)
- [Python stack, lint, formatting, types and test source](docs/python.md)
- [ast-grep rules for linter gaps](docs/ast-grep.md)
- [Kotlin stack, format and lint with Gradle](docs/kotlin.md)
- [Compatibility and path migration](docs/migration.md)
- [Rule versioning and registration of rules and policies](docs/rule-versioning.md)
- [Shared Renovate governor preset](docs/governor-updates.md)
- [Shared mise tasks](docs/mise-tasks.md)
- [Shared mise tools](docs/mise-tools.md)
- [Shared release actions](actions/release/README.md)
- [Import tracking action](actions/import-tracking/README.md)
- [Shared dependency audit actions](actions/dependency-audit/README.md)

## Validation

The catalog uses Please Behave 3.1.0 or later and declares configuration format 2.
Its `.please/config.toml` imports bundles from the catalog's published revisions,
as any consumer does. Local checks in `.please/rules/checks/` run the unit tests,
which live next to the code as `test_*.py`. They use temporary local Git
repositories and mocked HTTP and must never call live AI providers or network APIs.
Workflow tooling and its offline tests live in `.github/scripts/` and run through
the same test gate. Python test files run concurrently in separate interpreters.
At pre-push, the runner selects tests affected by the changed paths and reports
what it selected. Documentation-only pushes select no tests. The full suite runs
at `check`, when the push context is unavailable or incomplete, or when a changed
path can affect tests beyond a known scope.
The report groups all output for each failing file and lists the five slowest files.
Git hooks and the `CI` workflow are the validation gates. The advisory Reviews run only in
the hooks and need `GEMINI_API_KEY` in the environment. See [AGENTS.md](AGENTS.md) for change boundaries and agent guidance.
