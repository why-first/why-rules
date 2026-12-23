# Why Rules

[![build](https://github.com/why-first/why-rules/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/why-first/why-rules/actions/workflows/ci.yml) [![rules](https://github.com/why-first/why-rules/actions/workflows/update-import-tracking.yml/badge.svg?branch=main)](https://github.com/why-first/why-rules/actions/workflows/update-import-tracking.yml) [![license](https://img.shields.io/badge/license-Apache%202.0-3949ab.svg)](https://opensource.org/licenses/Apache-2.0)

**A [Please Behave](https://github.com/please-behave/cli) ruleset that checks whether a repository keeps to the [Why specification](https://github.com/why-first/why).**

[Why](https://github.com/why-first/why) keeps requirements, decisions and components as structured files in a `why/` folder next to the code. Please Behave runs rules at Git hooks and in CI. This repository connects the two: import the ruleset and every commit and push verifies that the documentation is valid, linked, cited by tests and consistent with the code.

## What it checks

| Rule | Fails when |
| --- | --- |
| `why-artifacts` | An artifact violates its schema, an ID is duplicated, a file name differs from its ID or a local reference does not resolve. |
| `why-links` | A local Markdown link or anchor is broken, or a repository reference is missing from or unused in `why/repository.yaml`. |
| `why-citations` | An active requirement is neither cited by a test with `@verifies REQ-NNNN` nor carries a `test_exemption`, or a test cites a requirement that does not exist. |
| `why-upkeep` | An active artifact cites a replaced decision, a requirement, decision or component exceeds its size limit, or an artifact refers to an issue or pull request. |
| `component-consistency` | A code file belongs to no component or several, a component lists a missing file, the Rust dependencies between components differ from `depends_on`, or a requirement has no `area`. |

The rules run at `pre-commit`, `pre-push` and `check`, offline, with the schemas bundled. Each ends in PASS, FAIL (the repository is wrong) or ERROR (the check could not run); a tooling problem never passes silently. A repository without `why/` passes. Details of every rule are in [docs/why.md](docs/why.md).

```text
$ python3 rules/checks/why-citations/check.py
FAIL: REQ-0007: neither cited by a test nor exempted
```

## Use it

Import the ruleset in `.please/config.toml` and include its tools in `mise.toml`, both at the same full commit SHA:

```toml
[[imports]]
git = "https://github.com/why-first/why-rules.git"
path = "rulesets/why"
ref = "<FULL_COMMIT_SHA>"
```

```toml
include = [
  "git::https://github.com/why-first/why-rules.git//rulesets/why/mise.toml?ref=<FULL_COMMIT_SHA>",
]
```

Run `please sync` to resolve the import and install the Git hooks. The rules need Git, Python 3.11 or newer, `yq` v4 and Pandoc; the mise include provides the last two.

## See it in use

- [why-mcp](https://github.com/why-first/why-mcp) is a Rust product that documents itself with Why: [`why/`](https://github.com/why-first/why-mcp/tree/main/why) holds its requirements, decisions and components, its tests cite the requirements, and its [Please Behave configuration](https://github.com/why-first/why-mcp/blob/main/.please/config.toml) imports this ruleset. It exercises every rule, including the Rust dependency check.
- [why](https://github.com/why-first/why), the specification itself, has no code and shows the ruleset on a documentation-only repository.

## Limits

- Dependency checks between components cover Rust only. Other languages need module systems that differ too much to verify the same way; ownership of code files is still checked for every language.
- The rules read the working tree. Whether a linked repository really contains the referenced artifact is not verified.

## Contributing

See [AGENTS.md](AGENTS.md). This repository is governed with Please Behave; run `mise install`, then `mise exec -- please sync --yes` to install the hooks.

## License

[Apache License 2.0](LICENSE).
