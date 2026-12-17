# Rule and policy versioning and registration

Each rule declares its version in `rule.toml` as `version = "A.B"` or `version = "A.B.C"`; `A.B`
reads as `A.B.0`, so changing `1.2` to `1.2.0` is no new version. Start new rules at `1.0`.
Whenever the rule digest changes, assign a new version in the same commit or in an earlier
unpushed one. The digest covers every tracked file of the rule directory, including the parsed `rule.toml`, `rule.yaml`, scripts and review prompts,
and the tracked files of the paths the rule declares as shared code in `shared_paths` of its `rule.toml`.
It does not cover a set's tools, adapters or host tools. The
[decisions of please-behave/why#96](https://github.com/please-behave/why/issues/96) define the
forms and when to raise PATCH, MINOR or MAJOR; this repository does not restate them.

Each Rule Set declares a `version` of the same forms and a short display `name` in
`ruleset.toml`. Start new sets at `1.0`. Raise the set version in the same way
whenever a member rule's version changes or the parsed content of `ruleset.toml` beyond
the version changes,
including the membership, the display name and the execution points (`run_at`), or `ruleset.yaml`
changes. The top-level `kind` and `format` header keys are outside both digests. Adding or editing
only those keys needs no version bump. The set's `mise.toml` tool pins also stay outside its digest.
Each `policy.toml` declares a version in the same form. Assign a new version when its
parsed content changes beyond the version and the top-level `kind` and `format` header.
The [ledger's canonical order](https://github.com/please-behave/ledger/blob/main/why/contracts/rule-digest/policy-digest.md)
means that reordering assignments, stages or list members does not require a new version.
Changing digest content under the same version produces a ledger conflict.
The [`rule-versions`](repository-conventions.md#rule-versions) Check enforces these changes locally
and accepts any different version.

At `pre-commit` the Check compares the staged change with the merge base of `HEAD` and
`@{upstream}`, the last pushed state, and with `HEAD` only when there is no upstream. A version
bump in an unpushed commit therefore covers a later amend of that commit, and also a further
unpushed commit, just as `pre-push` accepts one bump for everything it publishes; registration
sees only pushed states. Detecting the amend and comparing with `HEAD^` was rejected: a
`pre-commit` hook cannot reliably tell an amend from a new commit.

The **Register rules** workflow runs on pushes to `main` that touch the
registration paths and on manual dispatch. On pull requests with the same paths it runs only
`please register --dry-run`, which builds and validates the registration documents without calling the
gateway or requesting an OIDC token and fails naming the path and field of an invalid document. After the deterministic governance
checks pass, `please register` submits the committed Rules, Rule Sets and policies owned
by the caller. A repository that only owns policies and has no `.please/config.toml`
uses the [register-only workflow](repository-conventions.md#rule-registration).
See [Gateway authentication](repository-conventions.md#gateway-authentication)
for the caller's permissions and secrets.

The Job Summary for register-only runs shows each policy's outcome. A new version is `created` and
repeating an identical registration returns `unchanged`. Changing registered
content without raising the version produces a `conflict` and fails the
workflow. Commit a new version to resolve a conflict. For a transient gateway
failure, rerun the workflow.

Consumers need Please Behave 0.21.0 or newer before adopting a catalog revision
with versioned rules, and 0.23.0 or newer for revisions whose Rule Sets declare `version`
and `name`. Revisions that use three-part versions or `shared_paths` need 3.0.0 or newer. Existing full commit pins keep pointing to the same
definitions. When using the catalog's Renovate presets, the consumer's
`please sync` check gates the catalog update until the governor can read it.

## Rule authors

A Check reads the run context from the path its `check.command` receives as `@context`. The
Please Behave [run context document](https://github.com/please-behave/cli/blob/main/why/contracts/run-context/document.md)
and its [JSON schema](https://github.com/please-behave/cli/blob/main/why/contracts/run-context/context.schema.json)
define its fields.

The `[[imports]]` in `.please/config.toml` pin this repository's own Rule Sets to a full commit.
A changed Rule therefore does not govern this repository until a later commit moves the pin, and
until then the repository's own files must satisfy the old Rule. When a change removes a
requirement, keep what the old Rule still demands, such as a section of `.editorconfig`.
Add the first catalog policy in a later commit after the self-import includes policy registration
checks.
