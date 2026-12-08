# Writing and changing Rules

## Run context

A Check that needs Git facts receives the path of the run context through the `@context`
token of its `check.command`, as `rules/checks/commit-message/rule.toml` does. The file is
JSON; read `execution_point` first and return ERROR for a point the Check does not support.
Facts that exist only at one point sit in their own section, such as `commit_message` at
`commit-msg`. The context holds Git facts and paths, never file contents, and can be
truncated. The fields, the schema and the truncation flags are defined by the Please Behave
[run context document](https://github.com/please-behave/cli/blob/main/why/contracts/run-context/document.md)
and its [JSON schema](https://github.com/please-behave/cli/blob/main/why/contracts/run-context/context.schema.json).
This catalog does not repeat them.

## The catalog checks itself with the pinned Rule

The `[[imports]]` in `.please/config.toml` pin this repository's own Rule Sets to a full commit.
A change to a Rule therefore does not govern this repository until a later commit moves
the pin, and until then the repository's own files must satisfy the old Rule. When a change
removes a requirement, keep the files that the old Rule still demands, such as a section of
`.editorconfig`, until the pin is updated.

A changed Rule also needs a new Rule version and a new Rule Set version in the same commit; see
[Rule versioning](rule-versioning.md). The `rule-versions` Check fails the commit otherwise.
