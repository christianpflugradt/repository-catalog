# New repository

This is the order in which a new repository becomes governed by the catalog: what to set up on
GitHub, which files each ruleset needs, and when each of them has to land. The linked sections hold
the content of each file; this page only says which ones a repository needs and when.

Pick the rulesets from the [catalog table](../README.md). Every repository imports
`repository-conventions`; the others add to it.

## 1. GitHub repository

Create the repository on GitHub **without** a README, license or `.gitignore`, so that `main` does not
exist there yet and the first push creates it. If it was created with an initial commit, fetch it and
rebase the local `main` onto `origin/main` before the first push.

Settle these before the first push, because the first CI run reads them:

| Ruleset | Repository settings | Secrets |
| --- | --- | --- |
| `repository-conventions` | Renovate app enabled for the repository | `GEMINI_API_KEY` for the advisory Reviews; `GATEWAY_URL` for attestation and registration, with the gateway allowing the repository ([Gateway authentication](repository-conventions.md#gateway-authentication)) |
| `open-source-software` | Public; a description of at least 30 characters and 3 to 10 topics ([`github-metadata`](open-source-software.md#quality-assurance)) | `STATISTICS_TOKEN` only with a Statistics workflow |
| `private-repositories` | Private; the account's Actions spending limit at $0 ([Private repositories](private-repositories.md)) | none |

No Rule of the catalog reads custom properties. A governance policy selects the repositories that must
run a Rule Set by class: add the repository to the `repositories` list of each class it belongs to, or,
for an `attribute` class in an organization, set the custom property the class names.

## 2. Local files in landing order

Start with `git init -b main`; all work, including the initial commit, happens on `main`.

### Tools and hooks

1. `mise.toml` with the governor pin, the `format` and `setup` tasks ([Mise baseline](repository-conventions.md#mise-baseline),
   [Mise setup](repository-conventions.md#mise-setup)) and one include of `rulesets/<ruleset>/mise.toml` per imported ruleset
   ([Shared mise tools](mise-tools.md#import)). Also pin `python` 3.11 or newer, which the catalog's Rule scripts run on,
   and `uv` for the Python ruleset. Run `mise install`.
2. `.please/config.toml` with `kind = "please-behave/project"`, `format = 2`, a `project` name, a `[publish]` table with
   `run_at = ["pre-commit", "commit-msg", "pre-push"]` (the hooks deliver their records with it, and
   `please register --dry-run` refuses to run without it), one `[[imports]]` entry per ruleset and the two Gemini adapter
   imports ([Configuration](../README.md#configuration) lists the parameters of each ruleset). Pin each import to the
   commit its `updates/<import path>` tracking branch points to ([Content-aware tracking](governor-updates.md#content-aware-tracking)),
   and the mise includes to the same commit.
3. The files that `please sync` needs: `AGENTS.md` (the `agents-quality` Review names it as context) and the commit scopes
   file named by `commit-message.scopes_file`, for example an empty `.please/commit-scopes.txt`.
4. `.please/reports/.gitignore` containing `*`, so the run reports stay out of Git.
5. `mise exec -- please sync --yes` resolves the imports and installs the hooks. Run it again after every change to
   `.please/config.toml`; until then the hooks stop without running checks.

### Before the first commit

The pre-commit hook checks these files of `repository-conventions` and of the language rulesets:

- `.editorconfig` ([EditorConfig baseline](repository-conventions.md#editorconfig-baseline))
- `renovate.json` ([Renovate baseline](repository-conventions.md#renovate-baseline)); a private repository adds the
  rebase settings of `private-renovate` ([Private repositories](private-repositories.md))
- the configuration files of each language ruleset, such as `.ruff.toml` and `pyrightconfig.json` for Python
  ([Python](python.md), [TypeScript](typescript.md), [Rust](rust.md), [Shell](shell.md), [Kotlin](kotlin.md)),
  and a local `lint` task if you want one ([Lint task](mise-tools.md#lint-task))
- the definitions of local Rules, see [Local Rules](#3-local-rules-and-registration)
- `.github/workflows/` with at least one workflow, such as the CI workflow below:
  [`workflow-syntax`](repository-conventions.md#workflow-syntax) returns ERROR while the directory is missing

### Before the first push

The pre-push hook checks these files:

| Ruleset | Files | Parameters |
| --- | --- | --- |
| `open-source-software` | `LICENSE`; `.github/workflows/ci.yml` calling `ci-check.yml`, with a versioned `runner` if not the default; optionally `.github/workflows/statistics.yml` ([Open-source software](open-source-software.md)) | `license.target` |
| `private-repositories` | `.github/workflows/ci.yml` calling `ci-check-private.yml` ([Private repositories](private-repositories.md)) | none |
| `security` | `.github/workflows/dependency-audit.yml` unless the repository has no dependency manifest ([Security](security.md)) | `dependency-audit-workflow.dependencies` |
| `releasable-open-source-software` | the `release` task or the `mise-tasks/release` include, `.github/workflows/release.yml` and `.github/release-artifacts.json` ([Releasable open-source software](releases.md)) | none |
| any, with local Rules | `.github/workflows/register-rules.yml`, see [Local Rules](#3-local-rules-and-registration) | none |

Pin every remote `uses` to a full commit SHA (`workflow-action-pins` of `security`); the shared workflows have their own
tracking branches below `updates/workflows/`.

Commit everything on `main`, then push the initial commit with `git push -u origin main`. At this first push neither
`@{upstream}` nor `origin/main` exists; [`rule-versions`](repository-conventions.md#rule-versions) then compares with the
empty tree, so every local Rule needs a valid initial version. Pushing another branch first ends in an ERROR that names
the missing references.

## 3. Local Rules and registration

A local Rule lives in `.please/rules/checks/<rule>/` with a `rule.toml`, a `rule.yaml` and the script its command runs.
Start it at `version = "1.0"` ([Rule versioning](rule-versioning.md)); `rule.yaml` must match the knowledge schema
([Rule knowledge schema](repository-conventions.md#rule-knowledge-schema)), and its command runs the tool directly,
not a mise task ([Rule commands](repository-conventions.md#rule-commands)).

A repository with local Rules registers them ([Rule registration](repository-conventions.md#rule-registration)).
`rule-registration-workflow` derives the required `paths` from the definitions present and rejects any other path, so
the caller of another repository, such as the catalog's with its `rules/` and `rulesets/` paths, does not fit. For a
repository with only local Checks, without Reviews or `shared_paths`, both filters list exactly these paths:

```yaml
name: Register rules

on:
  push:
    branches: [main]
    paths:
      - '.please/rules/checks/**/rule.toml'
      - '.please/rules/checks/**/rule.yaml'
      - '.please/config.toml'
      - '.github/workflows/register-rules.yml'
  pull_request:
    paths:
      - '.please/rules/checks/**/rule.toml'
      - '.please/rules/checks/**/rule.yaml'
      - '.please/config.toml'
      - '.github/workflows/register-rules.yml'
  workflow_dispatch:

permissions:
  contents: read

jobs:
  register:
    permissions:
      contents: read
      id-token: write
    uses: christianpflugradt/repository-catalog/.github/workflows/rule-registration.yml@<FULL_COMMIT_SHA> # updates/workflows/rule
    secrets:
      GATEWAY_URL: ${{ secrets.GATEWAY_URL }}
```

Add `'.please/rules/reviews/**/rule.toml'`, `rule.yaml` and the prompt for local Reviews, and each declared shared path.
`mise exec -- please register --dry-run` validates the committed registration documents without sending them; the
`origin` must point to the GitHub repository.

## 4. Lines to adapt in copied files

Some files are copied from a template or from another repository. These lines carry a reason that is true only where
they came from; adapt or remove them:

- `.ruff.toml`, from the [Ruff baseline](python.md#ruff): keep `D`, `COM812`, `ISC001` and `CPY001`. Each entry of the
  Scripts block needs its own reason in the new repository: `S603` and `S607` only when the code runs subprocesses such as
  `git`, `T201` only when scripts print their result, `INP001` only without importable packages, `PT009` and `PT027` only
  with `unittest`, and `TRY003`, `EM101` and `EM102` only when messages are written inline. Rewrite each comment for the
  code it excuses. Drop every `[lint.per-file-ignores]` entry copied from another repository.
- `.editorconfig`: the baseline sections stay as they are. Keep a file-type section, such as the catalog's
  `[*.{py,mjs}]`, only for languages the repository has, and say in its comment which files it covers.
- The catalog's local `python-tests` Rule (`.please/rules/checks/python-tests/`): `run.py` selects suites by the catalog's
  layout (`rules/checks`, `adapters`, `actions`, `.github/scripts`) and runs them concurrently. Replace the selection with
  the repository's test runner or layout. In `rule.yaml`, rewrite `purpose`, `problem`, `value`, `placement` and every
  condition that names the catalog's layout or concurrency, such as the one on separate interpreters, for what the new
  Rule does. In `rule.toml`, adapt `description` and start `version` at `"1.0"`.
