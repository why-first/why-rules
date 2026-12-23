# Why

Import the `rulesets/why` bundle if your repository documents with
the [Why specification](https://github.com/why-first/why/blob/main/spec/README.md).
The blocking `why-artifacts`, `why-links`, `why-citations`, `component-consistency` and `why-upkeep` checks read the
working tree at `pre-commit`, `pre-push` and `check`. They run offline with bundled schemas and use Git,
Python 3.11+, Mike Farah's `yq` v4 and Pandoc on `PATH`.
At `pre-commit` and `pre-push`, `why-artifacts` and `why-upkeep` run only when a file under `why/`,
`.please/config.toml`, `mise.toml` or, for `why-upkeep`, its exception file changes; at `check` they always run.
The other rules always run, because any file, a test or a source file can change their verdict.
`why-artifacts` and `why-citations` batch YAML reads per check and identify the file when parsing fails.

```toml
[[imports]]
git = "https://github.com/why-first/why-rules.git"
path = "rulesets/why"
ref = "<FULL_REVIEWED_COMMIT_SHA>"
```

Include `rulesets/why/mise.toml` in your `mise.toml` at the same commit (mise 2026.10 or newer), as
`git::https://github.com/why-first/why-rules.git//rulesets/why/mise.toml?ref=<FULL_REVIEWED_COMMIT_SHA>`. Run
`please sync` to resolve the import and install managed hooks.

## Artifacts

`why-artifacts` covers `*.yaml` directly under `why/requirements`, `why/decisions`
and `why/components`, and `why/contracts/<interface>/api.yaml`. Every
artifact must conform to its schema and have a unique ID, including IDs
inside a contract index. Requirement, decision and component filenames match
their IDs. Contract indices use the fixed name `api.yaml`.

Unqualified references in schema-defined fields must point to local artifacts.
For example, a requirement's `decisions` list points to the decisions that
shaped it. Qualified references of the form `alias:ID` are checked for
syntax and artifact kind. Contract documents are regular `.md` files and
optional schemas are regular `.json` files with an object or Boolean value.
A contract with `forwards` passes a payload on unchanged: an unqualified reference names another contract entry of the
repository, and the entry has no `schema`. A qualified one is checked for syntax, and `why-links` checks its alias.
Listed resources are regular local files of any type. Their paths are relative to the index and cannot traverse symlinks.

A repository without `why/` passes. Other artifact folders are ignored.
Schema and reference violations return FAIL. Invalid artifact YAML or a
required tool failing to run returns ERROR.

## The repository file and links

`why-links` checks local links and anchors in Markdown files tracked by Git or
present in the working tree and eligible to be added. It ignores fenced code
blocks and empty link targets such as draft book entries.

Describe the repository in `why/repository.yaml`: the current repository, the
repositories you link to and, optionally, where the code, the tests and the documentation live (see
the [specification](https://github.com/why-first/why/blob/main/spec/README.md#repository-file)).
Aliases must be unique across the file. Use an alias from the `linked` list for every
qualified reference in Markdown or a Why artifact. GitHub links to the same owner must name
the current repository or a linked repository. Each linked entry must be used by a qualified
reference or a link to its declared source. The `code`, `tests` and `docs` lists and `hub_degree` are validated against
the schema; the checks below use `code` and `tests`, and other tools such as the Why MCP use `docs`.

Without the file, local links still need to resolve and qualified references fail. Links to
GitHub are then treated as external links. The check uses only the repository snapshot. Checkout
identification by Git remote and verification of targets in other repositories are separate procedures.

## Test citations

A test cites a requirement with the marker `@verifies REQ-0012` (several IDs may follow, separated by
commas or spaces) on any line of a test file. `why-citations` reads the files matched by `tests` in
`why/repository.yaml`; without it, files in a `test`, `tests`, `__tests__`, `spec` or `specs` directory
and files with a test file name count, and the check says so in a note. Every cited ID must exist.
Every active requirement is cited by at least one test or has a `test_exemption`, never both.
Obsolete requirements are excluded. A repository without requirements passes.

## Components

`component-consistency` applies when `why/repository.yaml` lists `code` patterns; without them the
check passes and does nothing.

1. Every repository file matched by `code` and every file the Rust sources embed at compile time
   belongs to exactly one component's `files`. Embedded files come from `include_str!`, `include_bytes!`
   (relative to the source file) and `sqlx::migrate!`, which embeds the `.sql` files of its migrations
   directory (`migrations` unless named) next to the nearest `Cargo.toml`. This includes files below
   `why/contracts` that the code embeds. An embedded file that does not exist returns FAIL, so a file
   produced by a build step must exist when the check runs.
2. Every file a component lists exists and is part of the compiled product.
3. For each component that owns Rust modules, `depends_on` equals the dependencies observed in the
   source, in both directions, expressed between components. Dependencies come from `crate::` paths,
   the items `lib.rs` re-exports and, for a `main.rs` directly below a source root, the library crate
   name from `Cargo.toml`. A source root is the directory in which a `code` pattern starts, such as
   `src` for `src/**`. The Rule matches code patterns against tracked and non-ignored untracked files.
   If source roots overlap, the last matching root in declaration order wins. A module is the first
   path segment below its source root. Components that own no Rust module get ownership checks only.
   Mutual dependencies are printed as a note and do not fail.
4. Every requirement in `why/requirements` has a non-empty `area`, a free string chosen by the repository.

Test files are not part of the compiled product: the files matched by `tests`, or, without it, files
below a `tests` or `__tests__` directory and files named `tests.rs`, `*_test.rs`, `*_tests.rs`,
`*.test.*` or `*.spec.*`, and in Rust sources everything after the first test configuration attribute.

Violations return FAIL (1) and are listed individually; a pattern that starts in a missing directory,
a missing tool or unreadable artifacts return ERROR (2). Artifact structure and references stay with
`why-artifacts`.

## Upkeep

`why-upkeep` checks three rules of the specification for
[keeping artifacts current](https://github.com/why-first/why/blob/main/spec/README.md#keeping-artifacts-current).

1. A decision is replaced when another decision of the repository lists its unqualified ID in `supersedes`. An
   unqualified ID of it fails in active requirements, components, contract indices and their Markdown documents.
   Decisions and obsolete requirements may cite it.
2. Active requirements, decisions that are not replaced and components stay within their size limit, see below.
3. `#123`, `owner/repo#123` and links to GitHub issues or pull requests fail in artifacts and contract documents.
   Fenced code, inline code, link fragments and obsolete requirements do not count. A number sign with six or eight
   digits is read as a color such as `#251257`; write a shorter all-digit color as inline code.

Words are parts separated by whitespace. Contracts have no limit.

| Artifact | Counted fields | Limit |
| --- | --- | --- |
| Active requirement | `description` | 300 |
| Decision that is not replaced | `context`, `decision`, `rationale` | 600 |
| Component | `purpose`, `scope`, `out_of_scope`, `must_not` | 300 |

Do not rephrase an artifact to get below its limit: check whether it holds more than one requirement, decision or
responsibility, and split it if so. An artifact that is one thing can get an exception with the maintainer's consent in
`.please/why-size-exceptions.txt`: one line per artifact with its ID, its own limit and the reason. The limit is the
length at the time of the entry, rounded up to the next hundred.

```text
# ID      limit  reason
REQ-0012  400    One table of states that only holds as a whole.
DEC-0007  800    One choice whose rejected alternatives must stay together.
```

Empty lines and lines starting with `#` are ignored. An artifact with more words than its limit fails, fewer are always
fine. An entry fails when it is malformed or listed twice, or when its artifact is unknown, obsolete, replaced or within
the normal limit. The other two checks have no exceptions.

A citation of a decision in another repository is not checked, and partial supersession, open questions and
announcements in prose are left to review. A repository without `why/` passes; unreadable YAML returns ERROR.
