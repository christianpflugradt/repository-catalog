# Dependency audit actions

A dependency audit is built from small actions. Each audit action scans one target and records one report file; `report`
judges everything that was recorded. The workflow keeps what differs per repository: its schedule, the tools it
installs, which audit actions it calls and how often, and the severity from which it fails.

| Action | Scans | Needs on `PATH` |
| --- | --- | --- |
| `npm` | `package-lock.json` in `directory` (default `.`) with `npm audit` | `npm` |
| `cargo` | `Cargo.lock` in `directory` (default `.`) with `cargo audit` | `cargo-audit` |
| `python` | the locked versions of the `uv.lock` in `directory` (default `.`) with `pip-audit` | `uv`, `pip-audit` |
| `owasp` | the Dependency-Check JSON `report` that an earlier step produced | nothing |
| `report` | nothing: summary, failure from `fail-on`, upload of the reports | nothing, Python 3 |

```yaml
- uses: christianpflugradt/repository-catalog/actions/dependency-audit/npm@<FULL_COMMIT_SHA>
  with:
    directory: renderer
- uses: christianpflugradt/repository-catalog/actions/dependency-audit/cargo@<FULL_COMMIT_SHA>
  with:
    directory: backend
- uses: christianpflugradt/repository-catalog/actions/dependency-audit/report@<FULL_COMMIT_SHA>
  if: ${{ !cancelled() }}
  with:
    fail-on: medium
```

Call each audit action once per target, and `report` last. The audit actions never fail on findings and never on a scan
that could not complete: they record it, so that later audit steps still run and `report` shows everything at once.
`report` fails when a scan did not complete, when a finding reaches `fail-on` (findings of unknown severity always do, unless [suppressed](#suppressions))
and when no report was recorded at all, so a repository never passes by scanning nothing.

## The interface

An audit action records `$RUNNER_TEMP/dependency-audit/<name>.json`, one file per scan:

```json
{
  "schema": 1,
  "name": "npm renderer",
  "status": "complete",
  "findings": [{"id": "GHSA-…", "aliases": [], "severity": "high", "description": null, "url": null, "packages": ["pkg 1.0"]}]
}
```

`status` is `complete` or `error` (with an `error` message), `severity` is `low`, `medium`, `high`, `critical` or
`unknown`. A placeholder with status `error` is written before the scan starts, so a scan that dies is never missing and
never clean. A scan that is not covered by an action here is audited by any step that writes such a file; `report` knows
no ecosystem. `report` uploads the directory as the artifact `dependency-audit`, together with `extra-report-paths`.

## Suppressions

Some findings cannot be removed by an update or an override, for example a vulnerable package bundled in a tool. A
repository suppresses such a finding for a limited time in `.github/dependency-audit-suppressions.toml`, which `report` reads from
the checkout of the audit job (the input `suppressions` names another path; a named file must exist). Without the file
`report` behaves as before. The file is TOML because `tomllib` is in the standard library, so `report` runs on the bare runner Python (YAML would need PyYAML or `yq`) and `until` is a native date; it sits in `.github/` because the audit is a standalone GitHub workflow that does not depend on Please Behave, and the repository root stays with the product. The file belongs to `report` and is not uploaded: it is in the repository, and the summary
lists every active entry.

```toml
[[suppression]]
id = "GHSA-xxxx-xxxx-xxxx"      # the finding's id or one of its aliases, such as RUSTSEC-… or a CVE
reason = "Bundled in semantic-release's npm and unreachable; no fixed release exists."
until = 2027-03-31              # a TOML date without quotes, at most 183 days ahead
packages = ["tar", "glob 7.2.3"] # optional: a name, or a name and version as the report lists it
```

- `id`, `reason` (not blank) and `until` are required. An entry without one, with an `until` more than 183 days ahead,
  with an unknown key or an invalid file fails `report` with a message (exit 2) and nothing is judged: the file is
  never applied partially. A date in the past is not an error.
- An active entry (`until` today or later) keeps the finding in the summary with its reason and date, and the finding does
  not count against `fail-on`. This includes findings of unknown severity, which otherwise always fail.
- When `until` has passed, the finding counts again and the summary says that the suppression expired. Extend it with a
  new reason or remove the entry.
- An entry that matches no finding of any scan (the dependency was updated or replaced, or `packages` no longer
  matches) is a warning that the entry can be removed, never a failure. It is not judged while a scan failed.
- With `packages`, a finding is covered only when every package it names is listed; without it, the id alone decides.
- OWASP's own `owasp-suppressions.xml` stays as it is: Dependency-Check leaves those vulnerabilities out of its report,
  so they never reach this file.

## Python

`python` audits a locked project: `uv export --locked` turns the `uv.lock` into exactly pinned requirements, and
`pip-audit --no-deps --disable-pip` audits them without resolving anything. A `pyproject.toml` or a `requirements.txt`
without a lock lists ranges and no versions, so a scan of it audits what would be resolved today and not what is used;
it is an error here, and the project is expected to lock with uv.
