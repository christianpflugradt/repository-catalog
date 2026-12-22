# Python

Import `rulesets/python` in repositories with tracked `*.py` files, including
repositories that use Python for CI or Git hooks. Formatting, linting and
suppression checks run at `pre-commit`, `pre-push` and `check`. The stack, type and test
source checks run at `pre-push` and `check`. Each check reads tracked paths from Git and their
contents from the working tree.

```toml
[[imports]]
git = "https://github.com/christianpflugradt/repository-catalog.git"
path = "rulesets/python"
ref = "<FULL_REVIEWED_COMMIT_SHA>"
```

Include the [bundle's mise tools](mise-tools.md) at the same commit, remove
local Ruff, basedpyright and ast-grep pins, and keep Python 3.11 or newer and uv in your
own mise configuration. Run `mise install` and `please sync` before using the
hooks. The mise `pipx:` backend uses uv to install basedpyright from its Python
wheel, which supplies its own Node runtime. Initial installation needs the
wheels. Reinstallation from a populated uv cache works with `UV_OFFLINE=1`,
and all checks run offline once the tools are installed.

Inline suppressions such as `noqa`, `type: ignore`, `fmt: off` and
`ast-grep-ignore` fail the `python-suppressions` Rule. Record any Ruff or
basedpyright exception with its reason in the corresponding tool configuration.
The test source checks use their own exceptions files.

Remove the local `format-python` Rule after adopting the bundle. Keep the local
`format` task for writing Ruff's changes and continue to run tests with the
repository's own test Rule.

## Test source

The ast-grep checks report findings in tracked `test_*.py` and `*_test.py` files.
The Python interpreter on the check's PATH must support the repository's syntax.

- `python-skipped-tests` checks conventional `test_` functions and methods and
  their test classes, named `Test*` or directly derived from `unittest.TestCase`.
  It reports `pytest.mark.skip`, `unittest.skip` and literal disabling conditions
  in `pytest.mark.skipif(True, ...)`, `unittest.skipIf(True, ...)` and
  `unittest.skipUnless(False, ...)`. Platform and tool predicates, expected failures
  and runtime skip calls are allowed.
- `python-tests-without-assertions` checks top-level `test_` functions and methods
  of classes directly derived from `unittest.TestCase`. It reports a body that
  consists solely of `pass`, `...`, `assert True` or `self.assertTrue(True)`.
  Smoke tests and tests that check behavior through helpers are allowed.

The patterns match qualified decorator and base class names as written.
For a required exception, add a reasoned `path::name` entry using the function,
method or class name. See the [exceptions format](ast-grep.md#exceptions-file).

## Dependencies

Standalone scripts using the standard library can omit `pyproject.toml`.
Declare project dependencies, extras and dependency groups in
`[project]`, `[project.optional-dependencies]` and `[dependency-groups]`
respectively. Track a `uv.lock` beside each project that declares them.

The stack check rejects tracked pip and pip-tools requirements and constraints
files, Pipenv files, legacy setuptools and Flit configuration files, Poetry
and PDM lockfiles, PEP 751 lockfiles, Pixi files and Conda environment files.
It also rejects alternative declarations in `pyproject.toml` such as
Poetry, PDM, Pipenv, Pixi and legacy Flit tables, uv's legacy
`tool.uv.dev-dependencies`, dynamic project dependencies and inline script
metadata containing dependencies. The check recognizes conventional filenames.
See the packaging specifications for
[project metadata](https://packaging.python.org/en/latest/specifications/pyproject-toml/),
[dependency groups](https://packaging.python.org/en/latest/specifications/dependency-groups/),
[inline script metadata](https://packaging.python.org/en/latest/specifications/inline-script-metadata/)
and [pylock files](https://packaging.python.org/en/latest/specifications/pylock-toml/).

## Ruff

Use one root `.ruff.toml`. Select `ALL` and put a reason beside or immediately
above every global ignore and every per-file mapping. Keep path exclusions and
inline lint, type and formatter suppressions out of source. Use a documented
per-file ignore when the exception applies only to a particular script or group.

The trial used Ruff with `ALL` and a line length of 140 on the tracked Python
files in the catalog at `e1ed22f` and in Please Behave CLI at `be193c2`. Both
had missing type annotations, mandatory docstring and subprocess findings.
`COM812` produced 52 findings in the catalog and two in the CLI. Keep
annotation checks enabled and start every repository from the following
baseline. Ruff never decides these matters per repository, and code is not
bent to satisfy a rule that is ignored here.

```toml
line-length = 140

[lint]
select = ["ALL"]
ignore = [
  # Always: every repository carries these.
  "D",       # Require docstrings where they convey information the code cannot express.
  "COM812",  # Ruff's formatter owns trailing comma placement.
  "ISC001",  # Ruff's formatter can join string literals when it collapses lines.
  "CPY001",  # The license lives in LICENSE, not in file headers.
  # Scripts: standalone programs that print their result and call trusted tools.
  "INP001",  # Rule, workflow and check directories are standalone scripts, not importable packages.
  "T201",    # Scripts report their result on stdout by design.
  "S603",    # Scripts invoke git and other tools with controlled arguments on purpose.
  "S607",    # Scripts resolve git and other trusted tools from PATH on purpose.
  "PT009",   # Tests use unittest assertions; converting them to bare asserts adds churn without value.
  "PT027",   # Tests use unittest's assertRaises; the repository declares no pytest dependency.
  "TRY003",  # Failure messages are written where the failure occurs; exception subclasses per message add no value.
  "EM101",   # Same as TRY003: inline literal messages keep the failure and its reason together.
  "EM102",   # Same as TRY003: inline f-string messages keep the failure and its reason together.
]
```

Keep the first four in every repository. Drop the script entries that do not
apply, for example `PT009` and `PT027` in a repository that uses pytest, or
`INP001` in a repository with real packages. Move an entry to a per-file
ignore with its reason when only a few scripts need it. Keep threshold-based
rules such as line length enabled and tune the threshold where justified.

### Lint task: python-lint

```sh
git ls-files -z --cached --others --exclude-standard '*.py' | xargs -0 -r ruff check --config .ruff.toml --no-fix --no-fix-only --no-force-exclude --no-cache --
```

`python-lint` passes every tracked `*.py` file explicitly, including hidden directories, so Ruff's
own file discovery and exclusions do not apply, and every finding fails. See the
[lint task](mise-tools.md#lint-task) for the file selection.

## Types

`python-types` is skipped on pushes that change none of the following files:
Python sources (`*.py`), type stubs (`*.pyi`), `py.typed` markers,
`pyrightconfig.json`, `pyproject.toml`, or `uv.lock` at any depth, files under
the root `.basedpyright/`, the root `mise.toml`, or `.please/config.toml`.
It always runs at `check`.

Use one root `pyrightconfig.json` in JSON format.

```json
{
  "typeCheckingMode": "all"
}
```

The check passes all tracked sources to basedpyright, including files under
hidden directories, and reports diagnostics as failures. If basedpyright
reports a different file count, the check returns ERROR. When sources have a
hidden path, the check uses a temporary project outside the checkout to avoid
the tool's project-relative hidden-path exclusion. That project inherits the
repository configuration and checks the original files. With a uv project,
prepare its environment with `uv sync` during
setup so basedpyright can resolve project imports from `.venv`. Ruff's
annotation rules check that annotations are present. Basedpyright checks that
they agree with the code. See the [basedpyright configuration reference](https://docs.basedpyright.com/latest/configuration/config-files/).

### Lint task: python-types

```sh
project=$(mktemp -d) && trap 'rm -rf "$project"' EXIT
python=.venv/bin/python; [ -f "$python" ] || python=$(command -v python3)
extra=; [ -d typings ] && extra=", \"stubPath\": \"$PWD/typings\""
[ -d src ] && [ ! -e src/__init__.py ] && extra="$extra, \"extraPaths\": [\"$PWD/src\"]"
printf '{"extends": "%s/pyrightconfig.json", "executionEnvironments": [{"root": "%s"}]%s}\n' "$PWD" "$PWD" "$extra" > "$project/pyrightconfig.json"
git ls-files -z --cached --others --exclude-standard '*.py' | xargs -0 -r basedpyright --project "$project" --pythonpath "$python" --warnings
```

The temporary project inherits `pyrightconfig.json`, so the all mode applies, and keeps
basedpyright from skipping hidden directories such as `.github/`. It restores the defaults that a
project outside the checkout loses: the `typings` stub directory and a `src` layout. `--warnings`
makes warnings fail as in `python-types`, and the interpreter is the one of the Rule: `.venv` of a
uv project, otherwise the `python3` on the `PATH`. The snippet assumes the documented
`pyrightconfig.json` without `executionEnvironments`, `stubPath` or `extraPaths`; with those,
mirror the Rule's `outside_project` in
[`check.py`](../rules/checks/python-types/check.py).
