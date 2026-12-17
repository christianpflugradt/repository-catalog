# Kotlin

Import `rulesets/kotlin` in repositories with tracked `*.kt` files. Formatting runs
at `pre-commit`, `pre-push` and `check`. The stack, lint, suppression and skipped-test
checks run at `pre-push` and `check`.

```toml
[[imports]]
git = "https://github.com/christianpflugradt/repository-catalog.git"
path = "rulesets/kotlin"
ref = "<FULL_REVIEWED_COMMIT_SHA>"
```

Include the [ruleset's mise file](mise-tools.md#import) at the same commit pin to install
ast-grep. ktlint and detekt stay pinned Gradle plugins in each repository, where detekt
can use the build's classpath. The Gradle Rules require a working `./gradlew` and a JDK.
A missing JDK, wrapper or dependency cache returns ERROR. The repository's `setup` task
should warm the Gradle dependencies and plugins so the hooks run offline.

## Gradle calls

Every tracked `build.gradle.kts` that does not belong to a build of a tracked parent
(a `settings.gradle.kts` with `include(`) is a root. Each root is built with its own wrapper,
as `./gradlew --offline --console=plain <tasks>` from the root, without `--offline` when
`CI=true`. The Rules `kotlin-stack`, `kotlin-format` and `kotlin-lint` declare the
resource `gradle`, so they never run Gradle concurrently with each other or with local
Rules. Local Rules that call Gradle should declare it too.

## Rules

- `kotlin-stack`: tracked Kotlin; no `pom.xml`, Groovy `build.gradle` or `settings.gradle`;
  `gradlew` and `gradle/wrapper/gradle-wrapper.properties` tracked (no Windows script);
  `kotlin("jvm")` applied and `allWarningsAsErrors` set to true; the tasks `ktlintCheck`,
  `detektMain` and `detektTest` exist in every root (listed by one `./gradlew tasks --all` per root).
- `kotlin-format`: runs `./gradlew ktlintCheck`. The only ktlint configuration is
  `.editorconfig`: `ktlint_code_style` is set explicitly and every disabled `ktlint_*` rule
  has a reason as a comment on the line above. `additionalEditorconfig` in the build fails.
  A ktlint source set task reported as `NO-SOURCE` or `SKIPPED` although the project tracks
  Kotlin for it fails.
  At `pre-commit` and `pre-push`, the Rule is skipped unless changes include a `*.kt` or
  `*.kts` file, `.editorconfig`, `gradlew`, `gradle.properties`, or a file under a
  `gradle/` directory at any depth, the root `mise.toml`, or `.please/config.toml`.
  It always runs at `check`.
- `kotlin-lint`: runs `./gradlew detektMain detektTest`, so that types are resolved. The only
  configuration is one `detekt.yml` next to the build, used with
  `buildUponDefaultConfig = true` and `allRules = true`; every rule or rule set with
  `active: false` has a reason as a comment on the line above (above the rule name) or at
  the end of the line. A baseline, `ignoreFailures` and a `source` setting without
  `src/main` or `src/test` fail. A detekt task reported as `NO-SOURCE` or `SKIPPED`
  fails if the project tracks Kotlin for that source set. The Rule keeps the detekt
  Markdown reports and reads "number of kt files" from `build/reports/detekt/main.md`
  and `test.md` only for tasks that ran or were reported as `UP-TO-DATE` or `FROM-CACHE`.
  A count that differs from the root's tracked `*.kt` files is an ERROR. Keep the
  default report location and the Markdown report enabled. Tracked Kotlin outside
  `src/main` and `src/test` therefore needs to move there.
- `kotlin-suppressions` fails on `@Suppress`, `@file:Suppress`, `@SuppressWarnings`,
  `ktlint-disable`, `ktlint:disable` and `ast-grep-ignore` in tracked `*.kt` and `*.kts`
  files. Text inside strings passes. Record exceptions in the relevant configuration
  or Rule exceptions file, with a reason.
- `kotlin-skipped-tests` scans tracked `*.kt` and `*.kts` files with ast-grep. It flags
  classes and test functions annotated with JUnit's `@Disabled` or `@Ignore` or
  `@kotlin.test.Ignore`. Use a fully qualified annotation or a standard import for its
  short name. The scan does not resolve annotation aliases. If a skip must stay, list
  `path::name  # reason` in `.please/exceptions/kotlin-skipped-tests.txt`, keeping the
  backticks around a backtick-quoted Kotlin name. An invalid or stale exception fails.
  An unavailable scanner, invalid pattern, parser error or missing file match returns ERROR.

ktlint reports no analysed files, so for ktlint only a task without sources is detected.

### Lint task: kotlin-lint

```sh
./gradlew --offline --console=plain detektMain detektTest
```

Run the command from every [Gradle root](#gradle-calls); leave out `--offline` when `CI=true`.
The detekt tasks resolve types and fail on every finding, because the build may set neither
`ignoreFailures` nor a baseline. They analyse `src/main` and `src/test` as Gradle sees them,
tracked or not. The Rule additionally fails a detekt task that analysed no sources and compares
the analysed file count with the tracked Kotlin files.

## Baseline

The trial ran ktlint 1.8.0 (code style `intellij_idea`) and detekt 2.0.0-alpha.6 with
`allRules = true` on `Passbird-Updater` (7 files) and `Passbird` (373 files). Start every
repository from this baseline. Every deviation has a reason; thresholds are tuned
instead of rules disabled where that works.

```yaml
# detekt.yml
comments:
  # Readable code and names instead of comments; documentation only where the code cannot say it.
  UndocumentedPublicClass:
    active: false
  # Same reason as UndocumentedPublicClass.
  UndocumentedPublicFunction:
    active: false
  # Same reason as UndocumentedPublicClass.
  UndocumentedPublicProperty:
    active: false
complexity:
  TooManyFunctions:
    allowedFunctionsPerFile: 20
    allowedFunctionsPerClass: 20
    allowedFunctionsPerInterface: 20
    allowedFunctionsPerObject: 20
    allowedFunctionsPerEnum: 20
naming:
  FunctionNameMaxLength:
    maximumFunctionNameLength: 100
  # The is/has/are prefix forces unnatural names such as isEnabled for a property that reads well as enabled.
  BooleanPropertyNaming:
    active: false
potential-bugs:
  # Duplicates NamedArguments and flags calls of standard library functions such as minOf.
  UnnamedParameterUse:
    active: false
style:
  # Formatting belongs to ktlint; the rule disagrees with the layout that ktlint accepts.
  SpacingAfterPackageAndImports:
    active: false
  # Same reason as SpacingAfterPackageAndImports.
  MultilineRawStringIndentation:
    active: false
  MaxLineLength:
    maxLineLength: 140
  MagicNumber:
    ignoreEnums: true
    ignorePropertyDeclaration: true
```

```ini
# .editorconfig
[*.{kt,kts}]
ktlint_code_style = intellij_idea
max_line_length = 140
# The rule wraps class signatures that the intellij_idea style leaves to the author.
ktlint_standard_class-signature = disabled
```

```kotlin
// build.gradle.kts
ktlint.version = "1.8.0"

detekt {
    buildUponDefaultConfig = true
    allRules = true
    config.setFrom("$projectDir/detekt.yml")
}
```

Findings of the baseline in the trial: `Passbird-Updater` 51 (main) and 18 (test) in detekt
and 41 in ktlint; `Passbird` 1617 (main) and 597 (test) in detekt and only the five
`curly-spacing` findings in ktlint, see below. Max line length 140 matches the Ruff baseline
of the [Python ruleset](python.md).

`max_line_length = 140` keeps ktlint from joining lines that detekt's `MaxLineLength` then
rejects.

### Not part of the baseline

- `ktlint_standard_curly-spacing`: the five findings in `Passbird` are real formatting
  errors. Fix the code instead of disabling the rule.
- `ktlint_standard_function-naming`: the three `@file:Suppress` in `Passbird` cover JNA
  bindings in production code that carry the names of native C functions, not test
  functions. A section with a path glob in `.editorconfig` replaces them, with a reason:

  ```ini
  [src/main/kotlin/**/hotkey/**.kt]
  # JNA bindings carry the names of native functions.
  ktlint_standard_function-naming = disabled
  ```

  Test functions need no exception; `ktlint_function_naming_ignore_when_annotated_with`
  exists if a repository wants one.
- Repository-specific noise, not shared: `MagicNumber` in one terminal launcher file of
  `Passbird` (589 of 699 findings), `PropertyUsedBeforeDeclaration`, `NamedArguments`,
  `MissingUseCall` and `ForbiddenMethodCall` (`BigDecimal(String)`). Fix the code, or add a
  commented exception to the repository's own `detekt.yml` when it holds for the repository.
- Exceptions of a command line tool, found in `Passbird-Updater` and probably valid for any
  repository that is one: `ForbiddenMethodCall` without `print` and `println` (keep the other
  default entries), because the tool's output is its function, and `TooGenericExceptionCaught`
  without `Exception` in `exceptionNames`, because `main` reports every failure of a run. Add them,
  with the reason, to the `detekt.yml` of such a repository; they are not baseline.
- Compiler warnings that were suppressed inline, such as `UNUSED_PARAMETER` and
  `UNCHECKED_CAST`: change the code. The Rule `kotlin-suppressions` offers no other way.

## Shared exceptions across repositories

The baseline above is copied into each repository; nothing enforces that the copies stay
equal, and the Rules only check that every exception has a reason. When a migration
shows an exception that holds beyond one repository, add it to this baseline and mention
it in the migration.
