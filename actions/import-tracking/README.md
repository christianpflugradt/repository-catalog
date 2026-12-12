# Import tracking action

Moves the `updates/<part>` branches of a repository whose rulesets, adapters, task groups, actions or workflow families
other repositories import by full commit SHA. A branch moves only when the files of its part changed, so the update tool
of a consumer follows the branch and offers an update only then.

```yaml
on:
  workflow_run:
    workflows: [CI, Register rules]
    types: [completed]
    branches: [main]
permissions:
  contents: read
concurrency:
  group: update-import-tracking
  cancel-in-progress: false
jobs:
  publish:
    runs-on: ubuntu-26.04
    timeout-minutes: 30
    permissions:
      actions: read
      contents: write
    steps:
      - uses: actions/checkout@<FULL_COMMIT_SHA>
        with:
          ref: ${{ github.event.repository.default_branch }}
          fetch-depth: 0
          persist-credentials: true # The job token publishes tracking branches only.
      - uses: christianpflugradt/repository-catalog/actions/import-tracking@<FULL_COMMIT_SHA>
        with:
          require: ci.yml
          require-if-run: register-rules.yml
```

## The gate

Before it publishes, the action looks up the newest run of each named workflow for the checked-out commit:

| Run | `require` | `require-if-run` |
| --- | --- | --- |
| none | fails | passes |
| in progress | waits | waits |
| success | passes | passes |
| anything else (failure, cancelled, skipped, timed out) | fails | fails |

A run in progress is waited for up to `timeout-minutes` (default 20) and fails the action at the limit. A failure does not
wait for other runs. The workflow therefore ends green only for a commit that passed, and red otherwise: start it
on every finished run of those workflows, whatever the conclusion, so that a failure is a red run and never a skipped
or missing one, and check out the tip of the main branch so that every trigger judges the same commit. Without `require`
and `require-if-run`, the action publishes without a check.

The action needs Python 3, Git and the GitHub CLI on `PATH` (all present on GitHub-hosted runners), `actions: read` in the job
for the gate and a checkout with full history and persisted credentials. Which parts exist follows from the layout: `rulesets/<name>/ruleset.toml` with the Rules it lists,
`adapters/<name>/adapter.toml`, the first two levels below `mise-tasks/` and `actions/`, and one package per family of
reusable workflows (`ci-*`, `release-*`, `rule-*`, `statistics-*`).
