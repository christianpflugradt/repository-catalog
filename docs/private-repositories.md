# Private repositories

The `rulesets/private-repositories` set is for private repositories that run GitHub Actions on
the free plan's monthly minutes (2,000 Linux minutes across all private repositories; each job
is rounded up to a whole minute, macOS bills at 10x and Windows at 2x). It is not combined with
`open-source-software`, because the two define the CI workflow differently: that set also runs CI
on every push to `main` and on pull requests, this one does the same with bounded jobs. The bounds
hold only where a run uses these minutes, not on the owner's own runner. The set runs at `check` and `pre-push`
and adds to `repository-conventions`. Why each rule and the set exist is recorded in the
`rule.yaml` and `ruleset.yaml` files next to their definitions.

- `private-ci-workflow` requires `.github/workflows/ci.yml` to be the shared CI. On every runner:
  - `name: CI`, triggered by `pull_request`. Only a run on `main` is attested: the shared workflow
    publishes nothing for a pull request or any other ref.
  - Top-level `permissions` are exactly `contents: read`.
  - A job `check` that calls the shared workflow `ci-check-private.yml` pinned to a full commit SHA with no
    steps of its own. Follow [Gateway authentication](repository-conventions.md#gateway-authentication)
    for the job permissions and optional attestation delivery. Only runs with `GATEWAY_URL` can publish.
    A failed delivery leaves the verdict intact. An input `runner`, if set, names a versioned runner such
    as `ubuntu-26.04` (default) or the label `self-hosted` for the owner's own runner, which uses no allowance.
    A versioned label instead of
    `ubuntu-latest` keeps runner changes reviewable: Renovate proposes new runner versions as PRs,
    including the `runner` input of a calling job. Do not move to a runner that `arbitre` does
    not know yet; the `workflow-syntax` check of `repository-conventions` fails such a PR on purpose.
  - The check needs `yq` (v4) and Python 3.9+.

  On GitHub's runners the CI also has to be lean:
  - Beyond `pull_request` only `push` limited to `branches: [main]` and `workflow_dispatch` trigger it, never
    another branch, `schedule` or any other event, and no job uses `strategy.matrix`.
  - `concurrency` sets `cancel-in-progress: true` so a force-pushed PR branch does not keep billing superseded runs.
  - The shared workflow limits the job to 5 minutes.

  With `runner: self-hosted` none of this is required, and the limit is 20 minutes. Leave out `concurrency` there:
  every run then waits for the runner and is finished. A concurrency group would cancel a waiting run as soon as a newer one
  arrives, even with `cancel-in-progress: false`. `rule-registration.yml` has the same two limits.
- `private-renovate` requires `rebaseWhen: "conflicted"` in `renovate.json` and a `packageRules`
  entry with `rebaseWhen: "behind-base-branch"` for `please-behave/cli`, `please-behave/action` and
  the catalog's git URL. By default Renovate rebases every open PR whenever `main`
  moves, and each rebase reruns CI; one merged PR then triggers a rebase of all the others. Rebasing
  on conflicts only keeps it at roughly one run per PR. Without branch protection (not available
  on the free plan for private repositories) a PR that is behind still merges. The governor
  and ruleset pins keep the stricter policy, because a ruleset pin must be re-validated after a
  governor update that touches different files. The check reads the file, not Renovate's merged
  configuration.
- `private-visibility` runs at `check` only, in GitHub Actions, and fails when the repository is
  public. It needs `GITHUB_REPOSITORY` and, for a private repository, `GITHUB_TOKEN`, so pass
  `env: GITHUB_TOKEN: ${{ github.token }}` to the Please Behave step. Locally it returns ERROR (2),
  as `github-metadata` does.

The set cannot see billing. Keep the account's Actions spending limit at $0 (or without a payment
method) so exhausting the free minutes stops runs instead of charging; stopped runs leave
Renovate PRs without a check until the month resets.

A repository that installs private npm packages from GitHub Packages sets the input `github-packages: true` and
grants `packages: read` on the job `check` beside the permissions above. In the settings of each package, the
repository needs read access under "Manage Actions access". Only `mise run setup` receives the token. The shared
workflow itself names no permissions: the calling job sets them all.

The shared workflow supports the [same optional dependency caches](repository-conventions.md#ci-dependency-caches)
as public CI.

```toml
[[imports]]
git = "https://github.com/christianpflugradt/repository-catalog.git"
path = "rulesets/private-repositories"
ref = "<FULL_REVIEWED_COMMIT_SHA>"
```
