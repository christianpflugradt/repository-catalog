# Repository conventions

The `rulesets/repository-conventions` set runs at `pre-commit` and `check`.
The `duplicate-source`, `rule-versions` and `rule-knowledge-schema` Checks also run at
`pre-push`. The `todo-tracking` and `rule-registration-workflow` Checks run at `pre-push`
and `check`, the two commit message Rules run at `commit-msg` and the advisory
`AGENTS.md` Review runs at `pre-push` only. It requires
Please Behave 0.8.0 or later. It contains the `agents-size`, `editorconfig`, `mise-baseline`, `mise-setup`, `renovate-baseline`, `rule-commands`, `rule-knowledge-schema`, `rule-versions`, `todo-tracking` and `workflow-syntax` Checks, a deterministic
commit syntax Check, an advisory wording Review and an advisory `AGENTS.md` quality Review.

## Duplicate source

The blocking `duplicate-source` Check runs [jscpd](https://github.com/kucherenko/jscpd)
at `pre-commit`, `pre-push` and `check`. It reports copies of at least 75 tokens and five lines, within a
file or across files of the same language. The check uses Git's tracked paths and
includes hidden directories. It scans `.js`, `.mjs`, `.kt`, `.kts`, `.py`, `.rs`, `.swift`,
`.ts` and `.tsx`. jscpd has no shell support. It leaves out prose, configuration and lockfiles,
and it uses its default token comparison. It cannot determine whether independently written
logic is equivalent. Kotlin import lines are not compared, because files that use the same types
share them and nothing can be extracted.

The check leaves out tests, because repetition in tests is often deliberate and keeps them
readable. jscpd cannot tell test code from production code, so the check recognizes tests
best-effort by path. A file is a test when a directory of its path is named `test`, `tests`,
`Tests`, `__tests__`, `androidTest`, `testFixtures`, `test-support` or `test_support`, or when its name matches `test_*.py`,
`*_test.py`, `conftest.py`, `*Test.kt`, `*Tests.kt`, `*.test.*`, `*.spec.*`, `tests.rs`,
`*_test.rs`, `*Test.swift` or `*Tests.swift`. In Rust files the check also leaves out inline
`mod` blocks marked `#[cfg(test)]`; if such a block cannot be delimited, the file is compared
as a whole. Other tests inside production files and unconventional test locations count as
production source until the project lists them in its exceptions file.

No consumer configuration is needed. A project may add `.please/duplication-exceptions.txt`
for intentional repetition after reviewing the clone. Examples include checked-in generated
source and independent fixtures. Give each entry an immediately preceding `#` reason.
Use a literal repository-relative source path or a directory with a trailing slash.

```text
# Generated snapshots mirror the wire format of the supported releases.
generated/snapshots/
# This standalone example also appears in the tutorial package.
examples/standalone.py
```

A stale entry or a clone returns FAIL (1). Wildcards, a directory missing its
trailing slash, an invalid exceptions file, an unavailable tool, a failing jscpd run and a
report that lists more analyzed sources than were passed return ERROR (2). jscpd skips files
too short to hold a clone without saying which, so the rule cannot prove that every source was
read. A repository without any eligible sources passes.

Five consecutive runs per checkout on macOS (arm64) with Python 3.15.3, Node 26.15.0
and jscpd 5.4.3 measured the Check's wall time, including process startup and source
selection. The sample includes consumers with the highest eligible file counts or total
source sizes and minimal checkouts with and without a scan. Every run passed in under
three seconds.

| Checkout | First run | Next four runs |
| --- | ---: | ---: |
| Largest by eligible file count | 2.663 s | 0.457–0.510 s |
| Passbird | 0.836 s | 0.224–0.272 s |
| PumpBuddy (largest by eligible source bytes) | 1.079 s | 0.233–0.292 s |
| Please Behave Cockpit | 0.936 s | 0.202–0.248 s |
| Please Behave CLI | 0.355 s | 0.168–0.178 s |
| Repository Catalog | 0.197 s | 0.142–0.154 s |
| Smallest checkout with one eligible file | 0.138 s | 0.149–0.158 s |
| Why Rules (one eligible file) | 0.159 s | 0.136–0.138 s |
| Please Behave Docs (one eligible file) | 0.138 s | 0.142–0.156 s |
| Smallest checkout, no eligible files | 0.073 s | 0.063–0.068 s |

## EditorConfig baseline

The blocking `editorconfig` Check requires a root `.editorconfig` that states this baseline;
`pre-commit` and `check` read the working tree. A missing file returns FAIL (1), as does any
missing section or deviating value; an unreadable, non-UTF-8 or non-regular file returns ERROR (2).

```ini
root = true

[*]
charset = utf-8
end_of_line = lf
insert_final_newline = true
trim_trailing_whitespace = true
indent_style = space
indent_size = 2

[*.md]
trim_trailing_whitespace = false
```

Keys and values are compared case-insensitively; comments, order and spacing do not matter.
Additional sections and properties are the repository's own, so file-type overrides such as
`[*.{rs,py}]` with `indent_size = 4` are neither required nor inspected. The Check needs no
parameters and does not verify that files obey the file; use an EditorConfig-aware formatter or
linter for that.

## Mise baseline

Repositories share one task vocabulary through [mise](https://mise.jdx.dev/), so every
repository answers the same commands. The blocking `mise-baseline` Check requires the root
`mise.toml` to pin the Please Behave governor under `[tools]` and to define the task `format`.
`pre-commit` and `check` read the working tree. A missing file, tool or task returns FAIL (1);
an unreadable or invalid file returns ERROR (2).

```toml
[tools]
"github:please-behave/cli" = "<VERSION>"

[tasks.format]
description = "Format all source files"
run = "<formatters>"
```

- `format` rewrites every formatted file type of the repository. It is a convenience for
  developers and agents; Please Behave never runs it. Enforcement belongs to the repository's own
  rules, ideally one per formatter in check mode (for example `cargo fmt --check`,
  `ruff format --check`), so they run in parallel on their own files. A repository
  without a formatter may print a not-implemented message instead of leaving the task out.
  Splitting it into per-language tasks is the repository's own choice.
- A task counts when it has a non-empty `run` or `depends`. File tasks outside `mise.toml`
  are not recognized. Any other tool, such as `gh`, a formatter or a language runtime, is the
  repository's own decision and is not inspected.
- Add tasks beyond the baseline only for a good reason. Feedback comes from Git hooks,
  so a task that repeats a rule's command, such as `test`, does not belong. `lint` is the
  exception: it runs exactly the linters of the imported rulesets, for feedback before
  pre-push. Good reasons are an action without hook feedback (starting the application, publishing a preview), an artifact
  to produce, a command a workflow calls, or a feedback loop that is too long for the hooks. Discuss
  the last one before adding the task.

The Check needs Python 3.11+ for `tomllib`. It takes no parameters.

## Mise setup

The blocking `mise-setup` Check requires a `setup` task in the root `mise.toml`, under the same rules as the
[Mise baseline](#mise-baseline): a task counts when it has a non-empty `run` or `depends`, and file tasks outside
`mise.toml` are not recognized. The task fetches the locked dependencies that offline Git hooks and CI need, such as
`npm ci`, so that `mise install` followed by `mise setup` sets up a checkout. It is not specific to CI. A repository
without dependencies may print a not-implemented message instead of leaving the task out. The Check needs Python
3.11+ for `tomllib` and takes no parameters.

## Rule commands

The blocking `rule-commands` Check keeps local Rules on the tool they check. It fails when the
`check.command` of a local rule runs a mise task (`mise run`, `mise r` or
`mise tasks run`, also inside a shell wrapper) or when a script of the Rule that the command names
does. `mise exec -- ...` is allowed: it only puts the pinned tools on the path. It also fails when the
root `mise.toml` defines a task named `test`. The pre-push Rule runs the whole suite, while an agent
runs only the tests of the code it changed; a `test` task invites running everything by hand. `lint`
and other task names, such as `test-ui`, are not affected. The Check scans local Rules in both
layouts and reports a repository with Rule definitions in both at once.

Each local Rule runs exactly one command, and a repository with independent components, such as a
TypeScript frontend and a Rust backend, has one Rule per component. The Check does not verify this,
because one command cannot be told apart from a bundle without parsing shell. A `mise run` hidden behind
a script that the Rule does not ship is not found. Rule directories of this catalog are not checked.

An invalid `rule.toml` or `mise.toml` is an ERROR. It runs at `pre-commit` and `check`, needs Python 3.11+
and takes no parameters. Measured in this catalog: about 0.08 s per run.

## Cockpit links in the Job Summary

Both shared workflows have the input `cockpit-links` (default `false`). With `true`, the Job Summary links to the
cockpit at the address of the organization or repository variable `PLEASE_COCKPIT_URL`; a called workflow uses the
variables of the calling repository. Without the input, the address is not passed to the run.

> **Warning:** The links disclose the cockpit address in the Job Summary, which is public in a public repository.
> Enable `cockpit-links` only in private repositories.

## CI dependency caches

The shared `ci-check.yml` and `ci-check-private.yml` workflows have optional package caches.
Each option defaults to `false` because restoring and saving a cache takes time, and the
benefit depends on the repository's setup.

| Input | Prerequisite | Cached data |
| --- | --- | --- |
| `cache-uv` | `uv` installed through mise and a root `uv.lock` | The package cache reported by `uv cache dir` |
| `cache-npm` | npm available after tool installation and one or more `package-lock.json` files | The package cache reported by `npm config get cache` |
| `cache-cargo` | One or more `Cargo.lock` files | Cargo registry index, downloaded crate archives and Git dependency database |
| `cache-gradle` | A Gradle Wrapper in the root or a subproject | Downloaded modules, dependency metadata, wrapper distributions, build classpath jars, artifact transforms and compiled Kotlin DSL scripts |
| `cache-cargo-target` | One or more `Cargo.lock` files | The `target` directory next to each `Cargo.lock`, so that dependencies are not compiled again |
| `cache-docker-images` | Docker images pulled during `mise run setup` or the checks, for example by Testcontainers | Every tagged image present after a successful check on `main` |

Every cache of the shared workflows, the mise tool cache and the package caches alike, is saved only on `main`; pull requests only restore. A cache saved by a pull request is not visible to `main`, and
every Renovate bump of `mise.toml` creates a new entry of up to 300 MB, which pushes older entries out once the
repository reaches GitHub's 10 GB limit.

Keys include the runner image, architecture and the relevant dependency files. The cache steps
run before `mise run setup`, which still runs every time. Cargo's `target/` and Gradle build
outputs are project-specific and can be evaluated separately. `cache-cargo-target` is that evaluation for Cargo:
it restores the newest `target` for the same compiler, falls back to the previous `Cargo.lock` state, and saves only
on `main` after a successful check, with `CARGO_INCREMENTAL=0`. Compare the Clippy, test and build Rules of a run with and
without a hit.

`cache-docker-images` answers the anonymous pull limits of Docker Hub and ECR Public, which shared runners
exhaust together. It loads the newest saved set before `mise run setup` and saves the tagged images again only
when the set changed, so the image names stay in the repository's code and no list in the workflow can drift. Its
key starts afresh every month, which drops images that are no longer used at the cost of one pull per month. Tools
pull only a missing image: Testcontainers, `docker run` and `docker compose up` do, while an explicit `docker pull`
asks the registry on every run and is replaced by `docker image inspect <image> || docker pull <image>`.

Set the applicable input to `true` in the calling `check` job's `with` block to try a
cache. Compare a first run and a run with a confirmed cache hit on the same commit,
including the cache step and `Fetch locked dependencies`. Leave unused inputs unset.
Put a short comment above each enabled input or an explicit `false` after a trial,
with the timing or other reason for the decision.

## Renovate baseline

Every repository is supervised by [Renovate](https://docs.renovatebot.com/), software or not: the
governor pin in `mise.toml` and the ruleset pins in `.please/config.toml` always give it something
to update. The blocking `renovate-baseline` Check requires a root `renovate.json` that states the
requirements below; `pre-commit` and `check` read the working tree. A missing or invalid JSON file,
or any missing requirement, returns FAIL (1); an unreadable, non-UTF-8 or non-regular file returns
ERROR (2).

```json
{
  "extends": [
    ":maintainLockFilesWeekly",
    "github>christianpflugradt/repository-catalog:renovate-governor"
  ],
  "lockFileMaintenance": {
    "automerge": true
  },
  "platformAutomerge": false,
  "minimumReleaseAge": "7 days",
  "packageRules": [
    {
      "matchUpdateTypes": ["major"],
      "minimumReleaseAge": "14 days",
      "matchPackageNames": ["!please-behave/cli", "!please-behave/action"]
    },
    {
      "matchUpdateTypes": ["minor", "patch", "pin", "digest"],
      "automerge": true
    },
    {
      "matchManagers": ["github-actions"],
      "minimumReleaseAge": "14 days",
      "matchPackageNames": ["!please-behave/action"]
    }
  ]
}
```

- `extends` contains the [governor preset](governor-updates.md), which keeps the governor and
  the ruleset pins current.
- Lock file maintenance runs at least weekly, so Renovate refreshes lock files itself instead of leaving
  transitive dependencies to age (fixes for transitive vulnerabilities arrive only this way). Either
  `extends` contains `:maintainLockFilesWeekly`, or `lockFileMaintenance` sets `enabled` to `true` and
  `extends` to `["schedule:daily"]` or `["schedule:weekly"]`, without an own `schedule`. The Rule does not
  evaluate schedules, so `:maintainLockFilesMonthly`, a bare `enabled` and a custom `schedule` are rejected.
  `:maintainLockFilesDaily` does not exist in Renovate and is rejected with a message saying so.
  Repositories without lock files meet the requirement without effect.
- `lockFileMaintenance.automerge` is explicitly set to `true` in the root `renovate.json`, including
  when a preset supplies the maintenance schedule. Renovate can then merge lock file maintenance PRs
  after successful checks. Any minimum release age for packages resolved during maintenance must be
  enforced by the package manager.
- `platformAutomerge` is `false`, so Renovate merges itself and no repository setting is needed.
- The default `minimumReleaseAge` is at least 7 days. Major updates and GitHub Actions need an
  entry with at least 14 days; an entry matches Actions through `matchManagers` with
  `github-actions`. Ages are written in days or weeks.
  The governor preset applies updates of `please-behave/cli` and `please-behave/action`
  immediately, and a later local rule would otherwise delay them. The major entry therefore
  needs `!please-behave/cli` and `!please-behave/action` in `matchPackageNames`; the GitHub
  Actions entry needs only `!please-behave/action`, because the governor is a mise tool that no
  GitHub Actions rule can match.
- An entry with `automerge` set to `true` covers at least `minor` and `patch` and not `major`, so
  major updates stay manual. `pin` and `digest` are optional. Vulnerability-fix PRs from the governor
  preset follow this entry and skip the cooldown, see [vulnerability fixes](governor-updates.md#vulnerability-fixes).
- No entry that sets `groupName` or `minimumReleaseAge` can match the governance imports, the
  repository-catalog and why-rules pins in `.please/config.toml`, `mise.toml` and the workflows. The
  presets apply them at once in groups of their own; a later local rule would delay them or mix them
  into a pull request with third-party updates. An entry spares them when it lists managers without
  `custom.regex` (or excludes it), datasources without `git-refs` (or excludes it), update types
  without `digest`, package or dependency names that name neither repository and start with no
  pattern, or files outside `.github`, `.please` and `mise.toml`. A group of all updates under
  `.github/**` therefore fails; group GitHub Actions through `matchManagers` instead.

Exclude `please-behave/cli` and `please-behave/action` the same way from any other rule with a cooldown
that could match them, as the [governor preset](governor-updates.md) explains; for them the Check inspects
only the major and GitHub Actions entries. It reads the file, not Renovate's merged
configuration, so it cannot see a rule that another rule overrides. It does not verify that the
Renovate app is installed or that branch protection allows the merge. Everything else, such as
grouping that spares the governance imports, custom managers or `minimumReleaseAgeBehaviour`, is the
repository's own. The Check needs
no parameters.

## Workflow syntax

The blocking `workflow-syntax` Check runs `jactionlint --profile correctness` on the repository's GitHub workflows. A
repository that tracks no `.yml` or `.yaml` file under `.github/workflows/` passes without running it. It needs
`jactionlint` on `PATH`, which `rulesets/repository-conventions/mise.toml` provides. Issues return FAIL; a missing tool
returns ERROR.

## Rule versions

The blocking `rule-versions` Check enforces [Rule versioning](rule-versioning.md) before the
push. It checks catalog Rule and Rule Set directories plus `.please/checks/*/` and
`.please/reviews/*/` in the legacy layout or `.please/rules/checks/*/`, `.please/rules/reviews/*/`
and `.please/rulesets/*/` in the catalog-shaped layout. It does not check `policy.toml`, which
[needs no version](rule-versioning.md). Mixed local Rule or Rule Set definitions
fail. An invalid version fails with its path, also in a new definition. New definitions with a valid
version and removed definitions pass, including a move between local layouts. A failure for an unchanged version ends with a short guidance block that
names the PATCH, MINOR and MAJOR levels for the failed kinds (Rule, Rule Set) and links
[why:DEC-0039](https://github.com/please-behave/why/blob/main/why/decisions/DEC-0039.yaml).

It runs at `pre-commit`, `pre-push` and `check` and compares:

- `pre-commit`: the staged change with the merge base of `HEAD` and `@{upstream}`, or with `HEAD`
  when there is no upstream; a repository without a commit passes.
- `pre-push`: `HEAD` with `@{upstream}`, falling back to `origin/main`. When neither exists and the
  push creates `main` on the remote from `HEAD`, the first push of a
  [new repository](new-repository.md), it compares with the empty tree, so every definition needs a
  valid version. Git reports the create from the remote's own refs, so an unfetched remote that has
  `main` is not mistaken for an empty one.
- `check`: the working tree, including untracked files, with `origin/main`.

Any other missing base reference is an ERROR that names the missing references, so fetch
`origin/main` before running `check` in a fresh clone. The check needs only Python 3.11+ and Git and makes no network calls.

It sees only Git state, not what the gateway has registered. It prevents changed content with an
unchanged version, but cannot detect a `conflict` against a version registered from content that is
not in the compared history.

Measured in this catalog (53 Rules, 10 Rule Sets): about 0.1 s at `pre-commit` and `pre-push` and
0.3 to 0.4 s at `check` when Rule Sets changed.

## Rule knowledge schema

The blocking `rule-knowledge-schema` Check validates every `rule.yaml` beside a `rule.toml` and every
`ruleset.yaml` beside a `ruleset.toml`, so a document that registration would reject fails before the push.
Each document must parse as a single YAML document without duplicate keys and match the Rule or Rule Set
knowledge schema of the governor. A failure names the file and the offending field, or the line yq reports
for a syntax error such as an unquoted `: ` inside a string.

The schemas are copies of the governor's
[contract files](https://github.com/please-behave/cli/tree/main/why/contracts/rule-knowledge), kept with the
Rule as `rule.schema.json` and `ruleset.schema.json`. `please register --dry-run` validates only committed
documents and needs a network `origin`, so it cannot judge a staged change. When a governor update changes
the contract, update the copies in the same change; a schema keyword the check does not implement is an
ERROR. Limits the governor applies outside the schemas, such as size and nesting depth, are left to
registration.

It runs at `pre-commit` on the staged documents, at `pre-push` on `HEAD` and at `check` on the working tree,
including untracked files. It needs Python 3.11+, Git and yq v4 from `rulesets/repository-conventions/mise.toml`;
a missing schema or yq is an ERROR.

## TODO tracking

The blocking `todo-tracking` Check runs at `pre-push` and `check`. It fails on every line of a tracked
text file that contains the capitalised word `TODO` or `FIXME` without an issue reference:
`#N`, `owner/repo#N` or a URL containing `/issues/N`. `HACK` and `XXX` are not markers.
Binary files and the exceptions file itself are skipped. It checks that a reference is present, not that the issue
exists or is open.

A project may add `.please/exceptions/todo-tracking.txt` for files that contain the words
without meaning open work, such as fixtures and vendored templates. Each entry is
`path  # reason` for a tracked file. Exceptions cover the whole file, wildcards are not
allowed, and an entry that no longer matches fails.

```text
tests/fixtures/receipt.txt  # Receipt data contains the word as product text.
```

## Rule registration

A GitHub repository with its own rules registers the versions it owns. Add
`version = "1.0"` (or `A.B.C`) to a new rule and place `rule.yaml` beside its `rule.toml`. A Rule Set defined in a
`ruleset.toml` likewise needs a `version` and a `ruleset.yaml` beside it, and the caller's
`push.paths` must include them.
The local `.github/workflows/register-rules.yml` calls the shared
`rule-registration.yml` at a full commit SHA and passes the gateway URL.
Follow [Gateway authentication](#gateway-authentication) for permissions and
credentials.

Filter pushes to `main` and pull requests to the same paths: the rule's `rule.toml`, `rule.yaml`, any review
prompt and the `shared_paths` it declares (`dir/**` for a directory). Include the caller and `.please/config.toml` so changes to the registration
setup also run the job. The pull request run only validates with `please register --dry-run`, needs no `id-token`, and registers nothing. A manual dispatch on `main` can repeat registration. The
shared job runs the checks first and registers only if they succeed. The regular
CI workflow owns attestation publication.

For policies, include the repository-relative path to each `policy.toml` in both filters,
such as `policy.toml` and `governance/team/policy.toml`. A policy with assignment files
(`assignments/<id>/assignment.toml` beside it) also includes `assignments/**/assignment.toml`,
prefixed with the directory of the policy, such as `governance/team/assignments/**/assignment.toml`.
A repository that owns only policies and has no `.please/config.toml` includes the
caller and policy paths and sets `with.register-only: true` on the calling job. The shared workflow
installs a policy-capable CLI directly, validates pull requests with the same dry run, and uses
the Action's register-only mode on pushes to `main` and manual dispatches on `main`.

The offline `rule-registration-workflow` check runs at `pre-push` and `check` and needs Python
3.11+, Git and yq v4. It derives required filters from the definitions present, including
`.please/rules/checks/**/rule.toml`, `.please/rules/reviews/**/rule.toml` and
`.please/rulesets/**/ruleset.toml` where used, as well as their adjacent registration documents.
Mixed local layouts fail. Owners register imported rules from their own repositories.
The Please Behave documentation repository's example rules are fixtures.

### Gateway authentication

When Renovate updates the digest for `ci-check.yml`, `ci-check-private.yml`,
or `rule-registration.yml` to an OIDC-capable revision, grant these
permissions on the calling job in the same change.

```yaml
permissions:
  contents: read
  id-token: write
```

A reusable workflow can only use permissions its caller grants. Without
`id-token: write`, GitHub rejects the run at startup, including for CI callers
that publish no attestations.

Pass `GATEWAY_URL: ${{ secrets.GATEWAY_URL }}` under the calling job's
`secrets` for registration or to enable CI attestation delivery. Set the
secret to the gateway origin, for example `https://gateway.example.org`.
Registration and CI delivery authenticate with GitHub OIDC only. Use CLI 2.2.0
or later, pass only `GATEWAY_URL` and leave `auth` and `key_env` out of
`[publish]`, which the CLI rejects. The gateway must allow the caller repository
and expect the gateway origin as the token audience.

## AGENTS.md size

The blocking `agents-size` Check limits the root `AGENTS.md` by approximate tokens: each
run of letters, digits or underscores and each other non-whitespace character counts once.
This estimates context cost without a tokenizer; it is not a model token count. Size only is
checked, never content. `pre-commit` and `check` read the working tree; the rule has no
`pre-push` assignment, and `pre-push` would read `HEAD` if assigned. A missing file passes.
The required string parameter `max_tokens` is a positive integer, without a default, so each
repository states its own limit. Exceeding it returns FAIL (1); an invalid limit, unreadable,
non-UTF-8 or non-regular file returns ERROR (2).

```toml
[imports.rule_parameters.agents-size]
max_tokens = "1500"
```

When the Check blocks, shorten `AGENTS.md` instead of raising the limit.

## AGENTS.md quality

The bundle requires a root `AGENTS.md`: the review names it as context, so `please sync` fails
without it. The advisory `agents-quality` Review runs only at `pre-push` and only when `AGENTS.md` changed
(`review.trigger`), so an unchanged file never causes a model call. It supplies the whole
file once, as context (`include_content = false`), sends no change set and evaluates it against the rubric embedded in the
[prompt](../rules/reviews/agents-quality/prompt.md): contradictions, ambiguous precedence,
unexecutable or unverifiable instructions and unsafe directions. Optional improvements do
not cause FAIL. It needs its own adapter profile import, `adapters/gemini-flash`, besides
`gemini-flash-lite`, and `GEMINI_API_KEY`. The
[adapter](../adapters/gemini-flash/adapter.py) serves the unstable free tier: the review
lists two models (`gemini-3.8-flash`, `gemini-3.6-flash`) and starts with a random one. Each
retry switches to the other model after a wait of 10, 20, 30 and 45 seconds, for at most five
attempts. HTTP 429/500/502/503/504 and transient connection failures retry; other errors,
invalid or truncated responses and a missing key give ERROR at once. There is no overall
deadline (each request times out after 10 minutes), the output limit is 8192 tokens and
redirects are rejected. FAIL and ERROR stay visible but never block. The deterministic
`agents-size` Check runs first, and a failed Check prevents every Review.

## Commit messages

The commit Check and Review run at `commit-msg`. The Check accepts
`<type>[optional scope][!]: <description>`
with a nonblank description. Types come from
`rules/checks/commit-message/commit-types.txt`; scopes, when present, must match
an entry in the consuming project's scope file. Each file contains one exact,
case-sensitive value per line. The type list includes `config`.
Body and footer contents are not inspected.

The check needs Python 3.9+. It reads the commit-message file path from the
`commit-msg` run context, which Please Behave passes as `@context`.
Missing context, files or required parameters produce ERROR (exit 2); invalid
headers produce FAIL (exit 1); accepted headers produce PASS (exit 0).

Add this import to the consuming project's `.please/config.toml`:

```toml
[[imports]]
git = "https://github.com/christianpflugradt/repository-catalog.git"
path = "rulesets/repository-conventions"
ref = "<FULL_REVIEWED_COMMIT_SHA>"

[imports.rule_parameters.agents-size]
max_tokens = "1500"

[imports.rule_parameters.commit-message]
scopes_file = ".please/commit-scopes.txt"
```

Import the named adapter profile independently; no adapter profile or adapter
copy is needed in the consumer:

```toml
[[adapter_imports]]
id = "gemini-flash-lite"
git = "https://github.com/christianpflugradt/repository-catalog.git"
path = "adapters/gemini-flash-lite"
ref = "<FULL_REVIEWED_COMMIT_SHA>"

[[adapter_imports]]
id = "gemini-flash"
git = "https://github.com/christianpflugradt/repository-catalog.git"
path = "adapters/gemini-flash"
ref = "<FULL_REVIEWED_COMMIT_SHA>"
```

Pin both imports to reviewed full revisions. They use the same repository here,
but a consumer can select an adapter profile from a separate organization repository.
The [adapter profile package](../adapters/gemini-flash-lite/adapter.toml) references its
[adapter](../adapters/gemini-flash-lite/adapter.py) with `@adapter/adapter.py`.
`please sync` validates the definitions and cached resources without running the adapter;
subsequent hook execution uses the immutable cache offline for distribution.
Gemini calls themselves still require network and credentials. No dependencies
are installed automatically, and adapter profile ID collisions are errors.

Create `.please/commit-scopes.txt` in the consuming repository, for example:

```text
cli
config
docs
```

The named adapter profile requires Python 3.9+ and `GEMINI_API_KEY` in the environment of
the Git process. Keep credentials outside version control. Run `please sync` and
confirm the import and managed hook installation. It does not call Gemini.
Use a reviewed full commit hash to pin imported content.

On each commit or amend, the deterministic Check runs first. Syntax violations
block without a model call. The Review then evaluates only the captured first
line: English imperative wording and a specific action/target. Scope may provide
context. No word-count threshold, issue number or exhaustive description is
required. Routine dependency updates and recognizable reverts remain valid.

| Header | Wording expectation |
| --- | --- |
| `fix(settings): preserve keyboard focus after navigation` | PASS |
| `chore(deps): update dependencies` | PASS |
| `fix: fix stuff` | FAIL |
| `chore: do stuff` | FAIL |
| `feat: add stuff` | FAIL |
| `fix: fixed keyboard focus` | FAIL |

These are prompt acceptance examples, not deterministic predictions of an LLM's
judgment. The [prompt](../rules/reviews/commit-message-quality/prompt.md) is the shared
wording policy. The [Review](../rules/reviews/commit-message-quality/rule.toml) pins
`gemini-3.5-flash-lite` through adapter parameters; profile-level model defaults
cannot override that pin. Google documents this stable model and structured-output
support in the [model reference](https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite).

The [adapter](../adapters/gemini-flash-lite/adapter.py) uses Python's standard library and bounded HTTPS
`generateContent` requests with the complete prepared prompt and supplied JSON
Schema (`responseJsonSchema`). It has a 20-second HTTP timeout, a 2048-token output
limit and no fallback model. Transient connection failures/timeouts and HTTP
429/500/502/503/504 retry up to three total attempts, waiting 1 then 3 seconds.
Authentication errors and invalid, blocked, truncated or malformed responses are
not retried. A key that Google reports as invalid (HTTP 400, reason `API_KEY_INVALID`)
is named in the ERROR reason. The adapter deadline is 70 seconds for the whole process.
Redirects are rejected so the key is never forwarded to another endpoint. Non-successful HTTP
responses, blocked/truncated candidates, invalid/duplicate JSON and responses over 64 KiB produce ERROR:
the adapter writes the failure and Google's original error text to stderr, unmasked, and exits 2.
Please retains that output with the ERROR result (`please status --details`). Authentication,
network and availability failures remain visible as Review ERROR. The Review
is advisory: wording FAIL and adapter ERROR do not prevent a commit, while
deterministic syntax failures still block. Model judgment quality is not claimed
to be established.

Please Behave sends the whole commit message with line numbers and, because the Review sets
`include_content = false`, no content of the staged files and no change set. The prompt limits the
judgment to the header. The CLI validates cited lines and message stability. No comparison with
the actual change occurs.
These rules do not inspect commit ranges or PR titles. The Review runs only at
`commit-msg`, not in CI `check`, pre-push or release readiness. The deterministic `agents-size`, `editorconfig`, `mise-baseline`, `mise-setup`, `renovate-baseline`, `rule-commands`, `workflow-syntax` Checks run at `pre-commit` and `check`.

A direct `please run --at commit-msg` or offline preview has no Git message
argument and cannot run this set. Use a real Git commit/amend after setup, then
`please status --details` for saved evidence. The captured header is stored in the
local report; status does not review a later candidate message.

Rules live independently under `rules/checks/` and `rules/reviews/`. Sets refer
to their directories relative to this repository root; several sets may reuse
the same Rule. Resources stay together with the Rule's `rule.toml`.
