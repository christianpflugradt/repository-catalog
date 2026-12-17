# Compatibility and migration

## Repository rename

The repository is now `christianpflugradt/repository-catalog`, previously
`christianpflugradt/please-behave-governance`, because it catalogs more than Please Behave
policies. Documentation and import examples use the new name. Existing consumer pins are
unchanged; GitHub redirects the previous URL to the renamed repository.

## Adapter profile rename

Provider definitions are now adapter profiles. Packages live in
`adapters/<id>/adapter.toml`, imports use `[[adapter_imports]]` with
`path = "adapters/<id>"`, the package token is `@adapter/` and reviews select a
profile with `adapter = "<id>"`. IDs are unchanged. Consumers need the governor
0.18.0 or later and must update pins and paths together.

## Policy bundle restructuring

The repository is now `christianpflugradt/please-behave-governance`. New import
examples and the Renovate preset reference use that name. Existing consumer pins
are unchanged; the previous Git URL currently resolves to the renamed repository.
The local checkout directory can be renamed independently.

All sets now live under `rulesets/`. Consumers adopting the intermediate
`cb30851` layout must prefix their set paths with `rulesets/` when upgrading to
this layout. Provider paths and repository-relative Rule references stay unchanged.

Existing consumers pinned to full commits retain their configuration and behavior.
No consumer migration is part of this restructuring. New revisions use these
canonical paths; old aliases are not retained:

| Previous path | Canonical path | Meaning |
| --- | --- | --- |
| `commit-msg/conventional-commits` | `rulesets/commit-msg/repository-conventions` | Universal conventions, unchanged syntax Check and advisory Review |
| `repository-conventions`, `multi-point/license` | `rulesets/open-source-software` | License policy belongs to open-source software |
| `release/releasable-project` | `rulesets/releasable-open-source-software` | Now only the `release` task check; the release contract and its custom points were removed, and the Semantic Release and Release workflow checks were retired in favor of the shared release action and workflow |
| `multi-point/security` | `rulesets/security` | Unchanged independent security bundle |
| `release/readiness` | Retired | Legacy mixed bundle; full-commit pins retain it |

All bundles later moved from `rulesets/multi-point/<bundle>` to `rulesets/<bundle>`,
because bundles are organised logically and not per execution point. Existing pins keep
the old layout.

`rulesets/commit-msg/repository-conventions` moved to
`rulesets/repository-conventions` when it gained the `agents-size` Check at
`pre-commit` and `check`. It requires the required parameter `agents-size.max_tokens` and
a Please Behave release supporting per-reference `run_at` overrides. Existing pins keep the
previous layout and behavior; no consumer migration is part of this change.

The retired readiness set combined CI proof, security and license checks. It has no
canonical replacement: release and build process verification is outside the scope of
these bundles. Any migration must choose the applicable canonical bundles and
explicitly review coverage and parameters.

The Gemini provider path and ID stay `providers/gemini-flash-lite` and
`gemini-flash-lite`; its adapter now lives in that package as `adapter.py`.

Update pins and paths together only during an explicitly authorized migration.
Revalidate parameters and plans with the published governor before adoption.
The Renovate preset remains at `renovate-governor.json` with unchanged contents;
its documented preset URL uses the renamed repository.

## Historical runtime compatibility

This revision requires Please Behave 0.8.0 or later: checks receive their inputs as
arguments (`@context`, `@param/<name>`) and no `PLEASE_*` environment. Earlier
governors need an earlier pin. It uses `.please/` configuration. Existing Hannes consumers must retain the last compatible full
commit pin `86c1a09519de6e848e6f8a0110427ca8d136dd1c`. Historical pins remain usable.
For a runtime-only migration without wording reviews, published Please Behave
v0.1.0+ and pin `4825ec7d61ea01bd40cef3a126f107ef924f1666` retain the former
syntax-only set. Migrate the consumer to `.please/` and run `please sync`.


## Why ruleset moved to why-rules

The `rulesets/why` set and its Rules moved to [why-first/why-rules](https://github.com/why-first/why-rules) with the same paths. Change the `git` URL of the import and of the `mise.toml` include and pin a commit of that repository. The `renovate-governor` preset then tracks that pin on `main` in its own PR, like the catalog pins. Commits of this catalog before the move keep the set.

Before the move, the set was merged with the Why components:

The `rulesets/why` set now contains the component ownership Rule, which takes the code and test
locations from `code` and `tests` in `why/repository.yaml` instead of the `source_roots` parameter.
The repository file replaces `why/repositories.yaml`, and test citations use the `@verifies` marker
that the new `why-citations` Rule reads. Consumers migrate together with their next ruleset update:
rename the file, declare `code` and `tests`, mark the citations, remove the `rulesets/why-components`
import and its parameter, and drop local copies of these Rules. The `rulesets/why-components` set was removed once every consumer had migrated.

## Shell ruleset

Shell script checks moved from `rulesets/repository-conventions` to the new `rulesets/shell`:
the Rules `shell-scripts` and `format-shell` were removed, and `shell-stack`, `shell-lint`,
`shell-suppressions` and `shell-format` replace them (see [Shell](shell.md)). The change is breaking,
so `repository-conventions` is at version 2.0. Existing full commit pins keep the old Rules.

When updating the pin, repositories that track shell scripts import `rulesets/shell`, add the
root `.shellcheckrc` baseline and the `shell_variant` and `simplify` keys to the `[*]` section of
`.editorconfig`, and include `rulesets/shell/mise.toml` instead of local ShellCheck and shfmt pins.
Scripts without extension are now examined, and `.please/shell-exceptions.txt` keeps its semantics.
Repositories without shell scripts import nothing. Their `format` tasks may drop lines such as
`xargs -0 -r shfmt`, which never started shfmt without input. `repository-conventions` still ships
`shellcheck`, because `jactionlint` uses it for workflow `run:` blocks.

## Duplicate source code

Repository conventions 3.0 replaces the `duplicate-code` Check, which ran PMD CPD, with
`duplicate-source`, which runs jscpd and leaves out tests. Move the rule import and the
corresponding mise include together when Renovate updates the catalog commit, then run
`mise install` and `please sync --yes`. The update removes PMD and the Java runtime that the
baseline shipped and adds jscpd and Node. A repository that pins its own Java or Node keeps
that version.

Review the first findings. Tests are no longer compared, so findings that PMD CPD reported
only in tests disappear. jscpd also reads sources that made the PMD Rust lexer fail,
such as JSON or log escaping, so new findings can appear there. Share duplicated logic where the copies should evolve together. Use
a documented [path exception](repository-conventions.md#duplicate-source) for intentional
copies and for tests in unconventional locations. The exceptions file keeps its format. A
documentation-only repo with no supported tracked sources passes without an exceptions file.

## Local Rules without mise tasks

`rulesets/repository-conventions` gained the `rule-commands` Check. A consumer that adopts it
through the Renovate update of the catalog pin must make each local Rule in `.please/checks/*/`
call the real tool, such as the test runner, instead of `mise run ...`, and delete a `test` task
from the root `mise.toml`. `mise exec -- ...` stays allowed. Give each independent component its
own Rule.

## Catalog-shaped local layout

Upgrade to Please Behave 3.1.0 or later before adopting a catalog pin with
[configuration format 2](https://github.com/please-behave/cli/issues/294) headers.
The updated `repository-conventions` Rules accept both local layouts.

Move local checks and reviews to `.please/rules/checks/<id>/` and `.please/rules/reviews/<id>/`.
Move local Rule Sets to `.please/rulesets/<id>/` with their own `ruleset.toml` and
`ruleset.yaml`. Add the document's `kind` and `format = 2` to each local TOML
definition, including `.please/config.toml`. Update member references and both
registration workflow filters in the same migration. Use one local layout
throughout the repository. Headers leave the registration digest unchanged.
Moved definitions have new registration identities because their paths changed.
