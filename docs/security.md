# Security

The `rulesets/security` set runs four blocking checks at `check` and `pre-push`:

- `sensitive-files` rejects `.env` and `.env.*` filenames, except `.env.example`,
  `.env.sample` and `.env.template`, and files ending in `.tfstate` or containing
  `.tfstate.`. Matching is case-sensitive and applies in every directory.
- `secret-scan` scans file contents with Gitleaks.
- `workflow-action-pins` requires every `uses` of a remote action or reusable workflow in the files directly below
  `.github/workflows` to be pinned to a full 40-character commit SHA. Local references starting with `./` are exempt.
  Tags and branches fail, because they can be moved after review. A repository without workflows passes. It needs `yq`
  (v4) on `PATH` and Python 3.9+; a missing tool or invalid YAML returns ERROR.
- `dependency-audit-workflow` makes every repository decide how it handles dependency vulnerabilities. It verifies
  structure only, never that the workflow ran or passed, and it does not scan dependencies: scanners, reports,
  summaries, caches and severity handling are the repository's own. It needs the required parameter `dependencies`:
  - `audited` requires `.github/workflows/dependency-audit.yml`, which must exist and follow the shared structure:
    - `name: Dependency Audit`, triggered by `workflow_dispatch` and by exactly one `schedule` entry, never by `push`,
      `pull_request` or `pull_request_target`. The cron runs daily or weekly at a fixed time: day of month and month are
      `*`, the day of week is `*` or one weekday number, the minute is a number from 1 to 59 and the hour is 0 to 4
      (UTC, before 07:00 in Europe/Berlin in summer and winter time). A minute off the top of the hour avoids GitHub's
      busiest scheduling slot; for example `17 3 * * *`. Repositories with limited Actions minutes choose weekly.
    - A top-level `env` entry `AUDIT_FAIL_ON` with one of the literals `low`, `medium`, `high` or `critical` states the
      severity from which the audit fails. The rule checks that it is declared and valid; how the audit applies it is up
      to the workflow. Projects start with `medium` and raise it individually.
    - At least one job `audit` or `audit-<name>`, which calls at least one audit action of `actions/dependency-audit`
      (`npm`, `cargo`, `python`, `owasp`) and ends with its `report` action. All calls are pinned to the same full commit
      SHA, `report` runs with `if: ${{ !cancelled() }}` and takes `fail-on: ${{ env.AUDIT_FAIL_ON }}`. Python projects are
      audited from their `uv.lock`. The optional `.github/dependency-audit-suppressions.toml` is validated by `report` on every run
      (see the action's README), not by this rule. Top-level `permissions` are exactly `contents: read` and no job grants
      a write permission. Every `actions/checkout` sets `persist-credentials: false`, and every job sets `timeout-minutes`.
  - `none` declares that the repository has no dependencies. The rule then fails when any tracked or nonignored file in
    any directory has a name from the candidate list in `rules/checks/dependency-audit-workflow/manifests.txt` (for example
    `package.json`, `Cargo.toml`, `build.gradle.kts`, `pyproject.toml` or `requirements*.txt`; names are matched
    case-sensitively), so a manifest that appears later turns the declaration into a failure. The list names the
    candidates only; the rule does not check which tool the workflow uses for which ecosystem.

  Any other value of `dependencies` is an ERROR. Keep the audit independent of build and release workflows; the rule does
  not require or forbid a release dependency on it. It needs `yq` (v4) on `PATH` for `audited` and Python 3.9+; a missing
  tool or invalid YAML returns ERROR.

`check` examines tracked and nonignored untracked working-tree files, including
unstaged edits. Deleted files are excluded; ignored files are included only when
tracked. `pre-push` examines the current `HEAD` tree, independent of working-tree
or index changes. At managed pre-push, `secret-scan` also examines outgoing commits
for every ref in the push.

Requirements include POSIX `sh`, Python 3.12+ for `secret-scan`, Git, `yq` (v4)
and Gitleaks v8 supporting `gitleaks dir` and `gitleaks git` (tested with 8.30.1).
Install these tools explicitly before running checks.
Please Behave and these rules install no dependencies.

```toml
[[imports]]
git = "https://github.com/christianpflugradt/repository-catalog.git"
path = "rulesets/security"
ref = "<FULL_REVIEWED_COMMIT_SHA>"

[imports.rule_parameters.dependency-audit-workflow]
dependencies = "audited" # or "none" without any dependency manifest
```

Pin a full commit hash for reproducible imports. Run `please sync` to resolve
the import and install the managed pre-push hook.
See the scanner configuration and limitations below.

## Snapshot selection

The security and license rules take the snapshot from the run context's execution
point: `pre-commit` and `check` use `worktree`, `pre-push` uses `head`. Any other
execution point is ERROR.

At managed `pre-push`, `secret-scan` reads the pushed refs from the run context.
For an updated ref it scans the commits reachable from the local tip that the
remote tip cannot reach. For a new ref it scans the listed commits, reconstructing
the list from the local tip and the destination's remote-tracking refs if the
context omitted commits. A deleted ref adds no history scan. If the context marks
a range unavailable for another ref, the check returns ERROR and names the
destination ref and pushed commit. For an update, it also names the remote
commit. If that commit is missing locally, fetch the remote and retry the push.
If the pushed commit does not contain the remote commit, integrate the remote
branch (for example with `git pull --rebase` when pushing the current branch to
its upstream), then retry. `pre-commit`, `check`, and explicit `pre-push` runs
without push context examine only their selected snapshot.

## Scanner configuration and limitations

The `rulesets/security` ruleset uses `gitleaks dir` on a temporary
snapshot. `check` copies current tracked and nonignored untracked files;
`pre-push` reads snapshot blobs from `HEAD` directly, without export attributes.
It reads them through a single `git cat-file --batch` process, because starting
one process per file made the duration grow by about 10 to 15 ms per tracked
file. Building the snapshot of a synthetic repository with 5,000 tracked files
takes about 1.4 s, against more than 90 s with one process per file, measured in
a sandboxed session on a laptop.

The history scan uses `gitleaks git` on the diffs of outgoing commits, with
merge commits compared against their first parent. On a laptop with Gitleaks
8.30.1, a synthetic repository with 1,000 tracked text files and a push of three
commits on one branch took a median of 2.01 s with the history scan and 1.55 s
for the snapshot alone, over nine runs each.

For each history scan, Gitleaks uses `.gitleaks.toml` and `.gitleaksignore` from
the pushed tip of that ref. Snapshot scans use the files from the selected
snapshot. Gitleaks uses its built-in detection rules when there is no configuration.
The check ignores `GITLEAKS_CONFIG` and `GITLEAKS_CONFIG_TOML`. Use Gitleaks'
standard configuration allowlists for false positives. Keep any allowlists narrow
and review their changes.

File contents behind symlinks are never scanned, including when a working-tree
directory has been replaced by a symlink. The filename check still rejects a
prohibited symlink name. Git submodules and other nonregular entries cause the
content scanner to report ERROR because their contents are outside its snapshot
coverage. Git LFS files in `HEAD` are scanned as their committed pointer blobs.

PASS exits 0; detected violations exit 1; technical errors exit 2. Missing tools,
Git failures, invalid configuration, missing/malformed scanner reports and
inconsistent scanner results cannot produce PASS. Internally, Gitleaks receives
a dedicated findings exit code to distinguish detections from tool errors.
Findings show escaped filenames and rule IDs, without secret values or matching
lines. Raw tool output is suppressed because it may contain sensitive data.
Please Behave enforces the check's configured timeout.

These checks are complementary: a secret-free `.env` still violates the filename
policy, while a secret in an ordinary source file can fail the content scan.
Allowed template filenames remain subject to secret scanning. Filename matching
and Gitleaks detection cannot establish that every secret has been found.
Imported rules execute with the consumer's permissions; trust their source with
`please trust` and pin their revision. See
[governor updates](governor-updates.md#ruleset-pins) for the trust of this repository.
