# Shared mise tools

The Rules of a ruleset run external tools such as `jactionlint`, ShellCheck, `shfmt`, `yq` and
`gitleaks`. Each ruleset that needs tools ships them as `rulesets/<ruleset>/mise.toml`, so a
repository gets the tools its Rules require together with the Rules, and a Rule that needs a new
tool or version can never reach a repository without it.

| Ruleset | Tools |
| --- | --- |
| `repository-conventions` | `jactionlint`, `shellcheck`, `yq`, `github:pmd/pmd`, `java` |
| `security` | `gitleaks`, `yq` |
| `open-source-software` | `yq` |
| `private-repositories` | `yq` |
| `releasable-open-source-software` | `yq` |
| `why` | `yq`, `pandoc` |
| `python` | `ruff`, `pipx:basedpyright`, `aqua:ast-grep/ast-grep` |
| `typescript` | `aqua:biomejs/biome` |
| `rust` | `github:bnjbvr/cargo-machete`, `aqua:ast-grep/ast-grep` |
| `shell` | `shellcheck`, `shfmt` |
| `kotlin` | `aqua:ast-grep/ast-grep` |

`shellcheck` is listed in both `repository-conventions` and `shell`, at the same version.
`jactionlint` runs ShellCheck on the `run:` blocks of workflows when `shellcheck` is on the
`PATH`, so the baseline must keep providing it for repositories without shell scripts. mise
merges equal entries of several included files. Renovate's mise manager updates the dependency by
name, so one change should move both files. Keep the versions equal. The same applies to ast-grep
in the Python, Rust and Kotlin rulesets.

Languages, runtimes, formatters outside the imported rulesets and the pinned
`github:please-behave/cli` stay in the repository's `mise.toml`. Python and uv
are local tools in repositories that import the Python ruleset. The baseline ships Java
for PMD CPD. A repository with a Java pin keeps its own version.

## Import

Include the file of every imported ruleset in the root `mise.toml`, pinned to the same full commit
SHA as the `[[imports]]` entry of that ruleset (mise 2026.10 or newer):

```toml
include = [
  "git::https://github.com/christianpflugradt/repository-catalog.git//rulesets/repository-conventions/mise.toml?ref=<FULL_COMMIT_SHA>",
]
```

Entries of the repository's own `[tools]` override included ones, so drop local pins of these
tools instead of keeping two versions. An include does not nest.

## Updates

Both the `renovate-governor` and the `renovate-content-aware` preset track the `ref` of such an
include. With the content-aware preset it shares its dependency with the ruleset import, so one
PR moves the Rules and their tools together. Tool versions are maintained once, here, by Renovate's
mise manager.
