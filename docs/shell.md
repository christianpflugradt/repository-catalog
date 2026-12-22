# Shell

Import `rulesets/shell` in repositories that track shell scripts. The repository needs
at least one script, otherwise `shell-stack` fails. Formatting and suppression checks run
at `pre-commit`, `pre-push` and `check`. The stack and lint checks run at `pre-push` and
`check`. Each check reads tracked paths from Git and their contents from the working tree.

```toml
[[imports]]
git = "https://github.com/christianpflugradt/repository-catalog.git"
path = "rulesets/shell"
ref = "<FULL_REVIEWED_COMMIT_SHA>"
```

Include the [bundle's mise tools](mise-tools.md) at the same commit, remove local
ShellCheck and shfmt pins, and run `mise install` and `please sync` before using the hooks.
All four checks run offline once the tools are installed.

## Discovery

The Rules discover scripts by content, in any directory including hidden ones such as
`.github/scripts/`: every tracked `*.sh` and `*.zsh` file and every tracked file whose first line is
a shell shebang (`sh`, `bash`, `zsh`, `dash`, `ksh`, `mksh`, `ash` or `fish`, directly or through
`env`), with or without extension. Files named `gradlew` are skipped everywhere: `gradle wrapper`
regenerates them, so a fix would be lost. ShellCheck and shfmt receive the discovered scripts
as explicit arguments and never search for them.

## Stack

Every script has the shebang `#!/bin/sh` or `#!/usr/bin/env sh`, so it runs on the system's POSIX
shell. A script with another shebang, or none, fails unless it is listed in
`.please/shell-exceptions.txt`: one full repository path per line, no wildcards, blank lines and
lines starting with `#` ignored, so put the reason in a comment. An entry that is misspelled,
deleted or already an `sh` script fails. Listed scripts skip every check of this ruleset, because
ShellCheck cannot analyse zsh and shfmt is fixed to POSIX.

The trial evaluated requiring `set -eu` before the first command and dropped it: 17 of the 31 scripts
of `pflugradts` are sourced libraries, test cases and stubs, where it either has no effect or changes
the behaviour under test. ShellCheck's `check-set-e-suppressed` stays disabled for the same reason, see below.

## ShellCheck

Use one root `.shellcheckrc`. It sets `shell=sh` and `enable=all`, and every `disable=` carries a
reason in a comment beside or above it. A second `.shellcheckrc` or `shellcheckrc` anywhere in the repository
fails, because ShellCheck searches parent directories. The Rule passes `--rcfile` and removes
`SHELLCHECK_OPTS` from the environment, so the analysis is the same on every machine.

Inline directives (`# shellcheck disable=...`, `shell=...`, `enable=...`, `source=/dev/null`) fail the
`shell-suppressions` Rule, separately from findings. A `source=` hint for a real file may stay. The only
way to deviate is a `disable` with its reason in `.shellcheckrc`. The scan is line based: text that
looks like a directive inside a here-document or a string also fails, and the fix is to word it differently.

The trial ran ShellCheck 0.11.0 with `enable=all` and `shell=sh` on the 52 scripts of `pflugradts` (31),
`Passbird` (16) and `please-behave/docs` (5). The optional checks produced about 1,500 findings, nearly
all `require-variable-braces` (SC2250: 847, 469 and 40). Start every repository from this baseline, and fix
scripts instead of disabling further checks. `source-path` and `external-sources` resolve sourced files instead of
disabling SC1091.

```ini
shell=sh
enable=all
external-sources=true
source-path=SCRIPTDIR

# Style: $name is correct, and braces everywhere add noise without finding bugs.
disable=SC2250
# Style: unquoted variables that cannot contain special characters are no defect.
disable=SC2248
# Noise: commands in substitutions and conditions report masked return values for harmless pipelines.
disable=SC2312
# Noise: a function in a condition runs without set -e on purpose, and the scripts do not rely on it.
disable=SC2310
```

With this baseline 28 findings remain, which the trial leaves to each repository's own migration:
`add-default-case` (SC2249, five times) and variables that test cases and stubs receive from their
harness (SC2154, 23 times in `pflugradts`). Assign or require the variables, or add a default case.

### Lint task: shell-lint

```sh
git ls-files --cached --others --exclude-standard | while IFS= read -r file; do
  [ -f "$file" ] && [ "${file##*/}" != gradlew ] || continue
  grep -qxF "$file" .please/shell-exceptions.txt 2>/dev/null && continue
  case "$file" in
    *.sh | *.zsh) printf '%s\n' "$file" ;;
    *) head -n 1 "$file" | grep -Eq '^#![[:space:]]*(/[^[:space:]]*/)?(env[[:space:]]+(-[^[:space:]]+[[:space:]]+)*)?(sh|bash|zsh|dash|ksh|mksh|ash|fish)([[:space:]]|$)' &&
      printf '%s\n' "$file" ;;
  esac
done | tr '\n' '\0' | env -u SHELLCHECK_OPTS xargs -0 -r shellcheck --rcfile=.shellcheckrc --
```

The loop repeats the [discovery](#discovery) of the Rules, including hidden directories, and leaves
out the scripts listed in `.please/shell-exceptions.txt`. ShellCheck reads only the root
`.shellcheckrc`, `SHELLCHECK_OPTS` is removed as in `shell-lint`, and every finding fails. See the
[lint task](mise-tools.md#lint-task) for the file selection.

## Format

shfmt runs as `shfmt -d` on the discovered scripts and never writes. A passed `-ln` or `-s` flag
makes shfmt ignore `.editorconfig`, and a `[*.sh]` section would miss scripts without extension. So
dialect and simplification are set in the `[*]` section, which the Rule requires, and indentation
stays there too:

```ini
[*]
indent_style = space
indent_size = 2
shell_variant = posix
simplify = true
```

Keep the repository's `format` task for writing the result, using the same scripts, for example
`git ls-files -z --cached --others --exclude-standard '*.sh' | xargs -0 -r shfmt -w`. Add the extensionless scripts the task should
format.

## Evidence

A missing tool, an invalid `.shellcheckrc` (ShellCheck's SC1134), a syntax error and a shfmt that
does not recognise every discovered script are ERROR, never PASS. ShellCheck exits 2 when it cannot
process a given file, so a pass means every discovered script was analysed.
