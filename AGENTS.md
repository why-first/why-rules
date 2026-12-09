# Working on the Why rules

## Scope

- The ruleset checks the [Why specification](https://github.com/why-first/why). A change to the specification's schemas or reference rules lands here as a change to the matching Rule, its bundled schema and `docs/why.md` together.
- A Rule stays self-contained in `rules/checks/<rule>/` with its `rule.toml`, `rule.yaml`, schemas and `test_*.py`. Do not share code between Rules; duplicate a small helper instead.
- The bundle is `rulesets/why/`. Its `mise.toml` pins the tools the Rules run; consumers include it at the same commit as the import.
- Preserve PASS, FAIL (exit 1, a verdict about the repository) and ERROR (exit 2, every crash or missing tool) behind a catch-all guard around each entry point. Rules run offline, never write to the checked repository and never install anything.
- Keep a Rule small enough to read in one sitting. Add no speculative options.
- Rules are consumed by full commit SHA, so a published SHA keeps its layout. Do not rename Rule or bundle paths.
- This repository does not use Why itself. [why-mcp](https://github.com/why-first/why-mcp) is the worked example, linked from the README.

## Validation

- Run `mise install` and `mise run setup`, then `mise exec -- please sync --yes` to install the Git hooks. Keep them enabled.
- Run the tests of the Rule you change (`python3 -B .please/checks/python-tests/run.py`) and `mise run format` before committing; the pre-push hook runs the full suite. Run `mise run verify` for the deterministic CI checks.
- Renovate owns every pin. Never tag or publish without the owner's explicit instruction.
