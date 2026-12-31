# Governor and ruleset updates with Renovate

Extend `github>christianpflugradt/repository-catalog:renovate-governor` in
`renovate.json`. Declare the exact published governor in `mise.toml`:

```toml
[tools]
"github:please-behave/cli" = "<exact published version>"
```

Renovate's native mise manager tracks this entry using GitHub Releases. The shared
preset applies the governor update policy without a custom version-file parser.
Renovate opens PRs for newer stable
governors, including major versions, and auto-merges after checks pass. These
updates have no minimum release age; prereleases remain excluded. The preset
uses Renovate-managed PR auto-merge, requires passing checks and leaves ordinary
dependency cooldowns to each project, except for [npm](#npm-release-age). Updates occur on Renovate's runs, so this
does not promise an instantaneous update when a release is published.

The preset treats the `please-behave/action` GitHub Action like the governor: Renovate opens
a PR for each newer stable version, including major ones, and auto-merges it after checks
pass, without a cooldown.

Local package rules are applied after preset rules. Exclude `please-behave/cli` and
`please-behave/action` from any local cooldown or post-upgrade rule that could match them and
would override these exceptions, using
`"matchPackageNames": ["!please-behave/cli", "!please-behave/action"]`. A rule limited to
GitHub Actions needs only the action, a rule limited to mise only the governor. Do not add a local governor
version extraction or auto-merge implementation. Workflows read the same mise
entry and install that exact published binary before checks; `mise install`
provides it locally through the GitHub backend with checksum and available
artifact-attestation verification. The preset follows this repository's default branch, like other
shared Renovate policies; Please Behave runtime imports retain immutable pins.

## Ruleset pins

The same preset tracks the full-commit `ref` of every `[[imports]]` and
`[[adapter_imports]]` entry in `.please/config.toml` whose `git` is this
repository or [why-first/why-rules](https://github.com/why-first/why-rules), the two
import sources the catalog trusts. Renovate follows `main` and opens one PR that moves all
pins of this repository to the latest commit, then auto-merges it after checks pass,
without a cooldown. The why-rules pins have the same policy but move in a PR of their
own: the two repositories change independently, so a pin that needs a newer governor or
fails its checks must not hold back the other.
Git revisions carry no release timestamp, so the preset also sets
`minimumReleaseAgeBehaviour` to `timestamp-optional` for these pins. A project-wide
`timestamp-required` setting then does not hold them back; third-party dependencies keep
their own cooldowns.
Checks run `please sync` against the new revision, so a removed path or a Rule that
needs a newer governor fails the PR instead of merging. Such a PR stays open and is
rebased once the governor update has merged. `git` and `ref` may appear in either
order within an entry.

Importing from a Git repository requires the user's trust in it (`please trust`), which
the governor stores per user and never in a project. The reusable CI workflows
`ci-check.yml` and `ci-check-private.yml` run `please trust` for this repository and for
[why-first/why-rules](https://github.com/why-first/why-rules) before `please sync`, so CI
trusts only these two repositories and a change that imports from another one fails there
until a person reviews it and adds it to the trust steps. On a developer machine, run
`please trust https://github.com/christianpflugradt/repository-catalog.git` once
after updating to a governor that has the command. Trust the governor update first: a
workflow revision with the trust step fails on a governor that predates `please trust`.

### Changes the catalog must follow itself

The catalog governs itself through the same pinned imports, so a change to a Rule, a Rule
Set or a `run_at` value does not apply to the catalog until Renovate has moved its
self-import pins to a commit that contains it. Until then the hooks run the old revision:
they can pass while CI, rule registration or import tracking fail on the pushed commit.
Before pushing such a change, run the changed Rule's `command` from its `rule.toml` by hand
in the repository root, with `@rule` replaced by the Rule's directory, and fix what it
reports.

When the catalog's own caller or configuration must change to satisfy the new Rule, land
it in this order:

1. Push the Rule change alone. It must pass on the catalog as it is; if the new
   requirement contradicts the current caller or configuration, first land a version
   that accepts both forms and tighten it in a later change.
2. Wait until import tracking has published the commit and the Renovate PR that moves
   the self-import pins has merged.
3. Change the caller or configuration; the hooks now run the new Rule against it.

If the order was broken and `main` stays red, import tracking cannot publish and Renovate
cannot move the pins. Then, and only by the maintainer's decision, a one-time
hand-moved pin is the way out: in one commit, move all self-import `ref` values of this
repository to a commit already pushed to `main` that contains the Rule change, together
with the fix that makes `main` green, and let the hooks pass. The why-rules pins stay
untouched, and Renovate continues from the moved pins.

## npm release age

The preset sets `minimumReleaseAge: 7 days` for the npm datasource. `config:best-practices` lets
npm updates through after three days, while lock file maintenance runs `npm install --before` with
the repository's top-level `minimumReleaseAge`. With a direct dependency younger than that date,
npm can resolve endlessly until Renovate's execution timeout aborts the repository.

A repository with a top-level cooldown longer than seven days needs the same value in an npm package
rule of its own. A [vulnerability fix](#vulnerability-fixes) skips the cooldown and can still run
into this until it is old enough.

## Java release age

The `java-version` datasource returns versions without release timestamps. With
`minimumReleaseAgeBehaviour: timestamp-required` and `internalChecksFilter: strict`, a Java update
stays behind a pending `renovate/stability-days` check for good. The preset therefore sets
`timestamp-optional` for this datasource, so Java updates have no cooldown.

## Vulnerability fixes

The preset sets `osvVulnerabilityAlerts: true`, so Renovate opens fix PRs from the
[OSV.dev](https://osv.dev/) database, including RUSTSEC advisories without a GitHub
advisory alias. This does not depend on the GitHub Dependabot alerts of the repository, which
`vulnerabilityAlerts` needs. The OSV database is downloaded and queried offline, so no token or
app permission is required. Renovate documents the option as experimental.

- Renovate looks up only direct dependencies in OSV (`pep621`/uv is the exception). A vulnerable
  transitive dependency of Cargo, npm or Gradle still arrives through lock file maintenance, or
  through a Dependabot alert where those are enabled.
- Vulnerability fixes bypass the `minimumReleaseAge` of a repository, schedules and the rate limits,
  because the defaults of `vulnerabilityAlerts` set `minimumReleaseAge: null`, `rangeStrategy:
  update-lockfile` and `schedule: []`. A fix inside the declared range changes only the lock file.
  Set `vulnerabilityAlerts.minimumReleaseAge` in a repository to wait for fixes as well.
- Fixes automerge only through the existing minor/patch `automerge` rule of the repository, so a
  major vulnerability fix stays a manual PR.
- `dependencyDashboard.osvVulnerabilitySummary` is independent and only lists findings.

## Content-aware tracking

To update only when imported package content changes, add
`github>christianpflugradt/repository-catalog:renovate-content-aware` after
`github>christianpflugradt/repository-catalog:renovate-governor` in the
`extends` array of `renovate.json`. Keep both entries; the baseline remains the
source of governor, Action and auto-merge policy. Consumers without the additional
preset retain whole-repository tracking.

The additional preset disables the inherited `main` dependency and replaces it
with separate dependencies tracking `updates/<import path>`. Within each import,
declare `git`, `path` and `ref` in that order. Runtime imports still use full
commit SHAs, and Renovate groups their updates into one PR with the existing
CI and auto-merge policy.

After CI and, where it ran, rule registration have succeeded for the tip of `main`, the
`Update import tracking` workflow advances these branches to that commit only when package content
differs. It starts whenever either finishes, waits for a run that is still going and fails when one
did not succeed, so its status is green only while the current state is tested, registered and offered.
A ruleset includes its directory and the complete directories of its referenced
Rules; an adapter profile includes its complete directory. The reusable workflows of one
family (`release-*.yml`, `rule-*.yml`, `statistics-*.yml`) form the package `workflows/<family>`. Git blob identities, paths and
file modes are compared, so additions, removals and executable changes count.
Changes to `.please/`, documentation outside packages, tooling or unrelated
packages do not advance a package branch. A pin-only merge therefore causes no
further update. Branch initialization may cause one initial pin update.

The preset also tracks the Why ruleset of [why-first/why-rules](https://github.com/why-first/why-rules), in the
`.please/config.toml` import and in the pinned `mise.toml` include, with the same package branches
(`updates/rulesets/why`) and the same group. That repository publishes them with the
[import tracking action](../actions/import-tracking/README.md).

Tracking branches point into `main` history and are never force-pushed. Publication
is serialized and atomic; late CI completions cannot roll branches backwards.
Missing Rule definitions, divergent history and removed packages fail publication
instead of silently treating missing content as unchanged. Package removal needs
an explicit consumer migration and tracking-branch retirement. To retry
publication, rerun CI for the source commit.
