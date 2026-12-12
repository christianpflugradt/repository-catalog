# Import tracking action

Moves the `updates/<part>` branches of a repository whose rulesets, adapters, task groups, actions or workflow families
other repositories import by full commit SHA. A branch moves only when the files of its part changed, so the update tool
of a consumer follows the branch and offers an update only then.

```yaml
on:
  workflow_run:
    workflows: [CI]
    types: [completed]
    branches: [main]
permissions:
  contents: read
concurrency:
  group: update-import-tracking
  cancel-in-progress: false
jobs:
  publish:
    if: >-
      github.event.workflow_run.conclusion == 'success' &&
      github.event.workflow_run.event == 'push' &&
      github.event.workflow_run.head_repository.full_name == github.repository
    runs-on: ubuntu-26.04
    timeout-minutes: 5
    permissions:
      contents: write
    steps:
      - uses: actions/checkout@<FULL_COMMIT_SHA>
        with:
          ref: ${{ github.event.workflow_run.head_sha }}
          fetch-depth: 0
          persist-credentials: true # The job token publishes tracking branches only.
      - uses: christianpflugradt/repository-catalog/actions/import-tracking@<FULL_COMMIT_SHA>
```

The action needs Python 3 and Git on `PATH` and a checkout of the tested commit with full history and persisted
credentials. Which parts exist follows from the layout: `rulesets/<name>/ruleset.toml` with the Rules it lists,
`adapters/<name>/adapter.toml`, the first two levels below `mise-tasks/` and `actions/`, and one package per family of
reusable workflows (`ci-*`, `release-*`, `rule-*`, `statistics-*`).
