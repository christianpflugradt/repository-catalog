# Rust

Import `rulesets/rust` in repositories with tracked `*.rs` files. Formatting
and suppression detection run at `pre-commit`, `pre-push` and `check`. The stack, lint,
test and unused-dependency Rules run at `pre-push` and `check`.

```toml
[[imports]]
git = "https://github.com/christianpflugradt/repository-catalog.git"
path = "rulesets/rust"
ref = "<FULL_REVIEWED_COMMIT_SHA>"
```

Include the [bundle's mise tools](mise-tools.md) at the same commit and remove
any local `cargo-machete` pin. Keep the Rust toolchain with the components
`clippy` and `rustfmt` in your own mise configuration; a missing `cargo`,
`clippy`, `rustfmt`, `cargo-machete` or `ast-grep` is an ERROR. The Rules never install
anything. Remove local `format-rust` Rules after adopting the bundle.

## Crate discovery

The Rules take no directory parameter. Every tracked `Cargo.toml` that is not a
member of another tracked workspace is a root, and each root is checked from its
own manifest (`--manifest-path`), so a crate in a subdirectory such as
`backend/` is covered and a crate added later is picked up automatically. A
tracked `*.rs` file below no root is a failure in `rust-stack` and an ERROR in
the other Rules. Workspace membership follows `members` and `exclude`; a crate
that is only a path dependency is a root of its own. Files that are not part of
a crate's module tree are not seen by Clippy or rustfmt.

## Stack

`rust-stack` requires tracked Rust, a tracked `Cargo.lock` beside each root and
edition 2024 for every package (also through `workspace.package`). A
`rust-toolchain` or `rust-toolchain.toml` fails, so `mise.toml` is the only
toolchain source. `-A`, `-W`, `--allow`, `--warn` and `--cap-lints` fail in
`rustflags`, `RUSTFLAGS` and `RUSTDOCFLAGS` of `.cargo/config.toml` and of the
root `mise.toml`.

## Lint baseline

This section is the single source of the shared lint configuration. Repositories
start from it and never narrow it for themselves. When a migration finds a
lint that has no value for any of the repositories, disable it here with a
reason and adopt the change everywhere. Otherwise fix the code or tune a
threshold. Every migration issue therefore ends by checking whether this
baseline should change.

```toml
[lints.rust]
unsafe_code = "forbid"

[lints.clippy]
all = { level = "deny", priority = -1 }
pedantic = { level = "deny", priority = -1 }
# Typical AI slop and unsafe shortcuts.
unwrap_used = "deny"
expect_used = "deny"
panic = "deny"
todo = "deny"
unimplemented = "deny"
dbg_macro = "deny"
allow_attributes = "deny"
undocumented_unsafe_blocks = "deny"
# Documentation lints that add nothing for unpublished crates.
missing_errors_doc = "allow" # Crates are not published; signatures and tests state the failures.
missing_panics_doc = "allow" # Panics are denied by lint, so the remaining ones are invariants.
```

Use `[workspace.lints]` with `lints.workspace = true` in each member for a
workspace. `rust-lint` verifies the deny levels, the lower priority of the
groups, `unsafe_code` at `forbid` and a reason, as a comment on the line or the
line above, for every lint set to `allow`.

The thresholds and the test allowances are parameters, not code, and live in an
optional `clippy.toml`, the only other file `rust-lint` accepts, and only with
keys ending in `-threshold` and the three `allow-*-in-tests` keys:

```toml
too-many-lines-threshold = 150
allow-unwrap-in-tests = true
allow-expect-in-tests = true
allow-panic-in-tests = true
```

Deliberately not enabled:

- `clippy::nursery`: its lints are not stable and change between releases, which
  costs effort on every toolchain update.
- `clippy::cargo`: for unpublished crates it mostly reports `cargo_common_metadata`
  and `multiple_crate_versions`.

The trial ran this selection on `please-behave/github-collector`. It found
`unwrap` in test code (now allowed by `clippy.toml`), missing `# Errors` and
`# Panics` sections, one 132-line function (threshold 150), a unit `match` and
a redundant `.ok().is_some_and(..)`; the remaining findings were `unwrap` calls
in production code. The first two are the baseline entries above, the others are
fixes. `please-behave/cli` is not yet part of the trial; the first migration
of a large repository extends it.

### Lint task: rust-lint

```sh
cargo clippy --manifest-path Cargo.toml --workspace --all-targets --locked -- -D warnings
```

Run the command once for every root of the [crate discovery](#crate-discovery), with the root's
manifest as `--manifest-path`, for example `backend/Cargo.toml`. `--all-targets` includes tests,
examples and benchmarks, and `-D warnings` makes every Clippy and compiler warning fail; the lint
levels themselves come from `Cargo.toml`. Cargo reads the sources of each crate's module tree,
whether tracked or not.

## Suppressions

`#[allow]`, `#![allow]`, `#[expect]`, `#![expect]` and `cfg_attr` with either fail
the `rust-suppressions` Rule, separately from lint findings. Occurrences inside
strings and comments pass. A comment with `ast-grep-ignore` fails too, because ast-grep
honours it and cannot switch it off. The only way to deviate is a lint level in `Cargo.toml`
with a reason, or an entry in the exceptions file of an ast-grep Rule.

## Tests

`rust-skipped-tests` fails on a function marked `#[ignore]`. `rust-tests-without-assertions` fails
on a `#[test]`, `#[tokio::test]` or `#[rstest]` function that holds no assertion; see
[ast-grep](ast-grep.md#tests-without-assertions) for what counts. Both pass the tracked
`*.rs` files to `ast-grep` explicitly, so files in hidden directories are covered, and return
ERROR for a missing tool, a file that does not parse or fewer analysed files than tracked.
List a justified exception as `path::name  # reason` in
`.please/exceptions/<rule>.txt`; see [the exceptions file](ast-grep.md#exceptions-file).

## Format and dependencies

`rust-format` runs `cargo fmt --all --check` for every root and fails on a
`rustfmt.toml` or `.rustfmt.toml`, so all repositories use the defaults.
`rust-unused-dependencies` runs `cargo-machete` for every root. Record a
justified exception under `[package.metadata.cargo-machete]` with a reason.
mise installs the tool through its `github:` backend, because the `aqua:`
registry has no entry for it.
