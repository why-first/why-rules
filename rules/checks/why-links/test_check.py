"""Offline tests for the Why repository file and link rule."""

import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import final, override

CHECK = Path(__file__).resolve().with_name("check.py")

GUIDE_README = (
    "See `shared:DEC-0001`, [a guide][guide], and ",
    "https://github.com/EXAMPLE-ORG/CURRENT/issues/1.\n\n",
    "[guide]: https://github.com/Other-Org/Guide/blob/main/README.md\n",
)

CODE_DECLARATION = (
    "repository: {alias: current, source: github:example-org/current}\nlinked: []\n",
    "code: [src/main/**, build.gradle.kts]\ntests: ['**/*Test.kt']\ndocs: [README.md, docs/**]\n",
)

DOCS_README = (
    "# Start\n\n",
    "[Here](#start) [Next][next] [Again](/docs/Next%20Page.md#heading-1) ",
    "[Marker](Next%20Page.md#marker) [File](../LICENSE) [Folder](../docs/)\n\n",
    "[next]: <Next Page.md#heading>\n",
)

FENCED_README = (
    "- [Draft]()\n\n",
    "````markdown\n```\n[Broken](missing.md) shared:DEC-0001 https://github.com/example-org/unlisted\n```\n````\n\n",
    "> ~~~markdown\n> [Broken](missing.md) shared:REQ-0001\n> ~~~\n",
)


@final
class WhyLinksTest(unittest.TestCase):
    root = Path()
    env: Mapping[str, str] = MappingProxyType({})

    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        env = os.environ.copy()
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR"):
            _ = env.pop(name, None)
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        self.env = env
        _ = subprocess.run(["git", "init", "--quiet", "--template="], cwd=self.root, env=self.env, check=True)

    def write(self, name: str, content: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text(content, encoding="utf-8")

    def declare(self, *linked: tuple[str, str]) -> None:
        lines = ["repository:", "  alias: current", "  source: github:Example-Org/current", "linked:" if linked else "linked: []"]
        for alias, source in linked:
            lines.extend((f"  - alias: {alias}", f"    source: {source}"))
        self.write("why/repository.yaml", "\n".join(lines) + "\n")

    def verdict(self, code: int, *messages: str, env: Mapping[str, str] | None = None) -> None:
        result = subprocess.run(
            [sys.executable, str(CHECK)], cwd=self.root, env=env or self.env, capture_output=True, text=True, check=False
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, code, output)
        for message in messages:
            self.assertIn(message, output)

    def test_declaration_used_by_markdown_yaml_and_github_links(self) -> None:
        self.declare(
            ("shared", "github:example-org/shared-repo"),
            ("contracts", "github:example-org/contracts"),
            ("guide", "github:other-org/guide"),
        )
        self.write(
            "README.md",
            "".join(GUIDE_README),
        )
        self.write("why/requirements/REQ-0001.yaml", "decisions: [contracts:DEC-0001]\n")
        self.verdict(0, "PASS")

    def test_code_and_test_locations_are_accepted(self) -> None:
        self.write(
            "why/repository.yaml",
            "".join(CODE_DECLARATION),
        )
        self.verdict(0, "PASS")

    def test_no_why_or_declaration(self) -> None:
        self.write("README.md", "[Other repo](https://github.com/example-org/other)\n")
        self.verdict(0)

    def forward(self) -> None:
        self.write("why/contracts/example/api.yaml", "contracts:\n- id: CON-0001\n  forwards: shared:CON-0002\n")

    def test_forwards_uses_the_linked_repository(self) -> None:
        self.declare(("shared", "github:example-org/shared-repo"))
        self.forward()
        self.verdict(0, "PASS")

    def test_forwards_with_undeclared_alias_names_the_contract(self) -> None:
        self.declare()
        self.forward()
        self.verdict(1, "api.yaml: CON-0001.forwards: undeclared Why alias shared in shared:CON-0002")

    def test_reference_without_declaration(self) -> None:
        self.write("README.md", "See `shared:DEC-0001`.\n")
        self.verdict(1, "undeclared Why alias shared")

    def test_unknown_and_own_aliases_are_not_linked(self) -> None:
        self.declare()
        self.write("README.md", "See shared:CON-0001 and current:API-0001.\n")
        self.verdict(1, "undeclared Why alias shared", "undeclared Why alias current")

    def test_undeclared_same_owner_repo_and_unused_entry(self) -> None:
        self.declare(("unused", "github:example-org/unused"))
        self.write("README.md", "[Unlisted](https://github.com/Example-Org/unlisted/pull/1)\n")
        self.verdict(1, "undeclared GitHub repository example-org/unlisted", "unused linked repository unused")

    def test_unrelated_owner_does_not_need_declaration(self) -> None:
        self.declare()
        self.write("README.md", "[Other](https://github.com/other-org/unlisted)\n")
        self.verdict(0)

    def test_same_source_different_aliases_can_have_unique_usage(self) -> None:
        self.declare(("shared", "github:example-org/shared"), ("alternate", "github:example-org/shared"))
        self.write("README.md", "See `shared:REQ-0001`.\n")
        self.verdict(1, "unused linked repository alternate")

    def test_duplicate_aliases(self) -> None:
        for entries in (
            (("current", "github:example-org/other"),),
            (("shared", "github:example-org/shared"), ("shared", "github:example-org/other")),
        ):
            with self.subTest(entries=entries):
                self.declare(*entries)
                self.verdict(1, "duplicate alias")

    def test_invalid_declaration(self) -> None:
        for content in (
            "repository: {alias: current, source: github:example-org/current}\n",
            "repository: {alias: Current, source: github:example-org/current}\nlinked: []\n",
            "repository: {alias: current, source: github:example-org/..}\nlinked: []\n",
            "repository: {alias: current, source: https://github.com/example-org/current}\nlinked: []\n",
            "repository: {alias: current, source: github:example-org/current}\nlinked: {}\n",
            "repository: {alias: current, source: github:example-org/current}\nlinked: []\nextra: false\n",
            "repository: {alias: current, source: github:example-org/current}\nlinked: []\ncode: []\n",
            "repository: {alias: current, source: github:example-org/current}\nlinked: []\ndocs: []\n",
            "repository: {alias: current, source: github:example-org/current}\nlinked: []\ndocs: [/docs/**]\n",
            "repository: {alias: current, source: github:example-org/current}\nlinked: []\ntests: [/src/**]\n",
            "repository: {alias: current, source: github:example-org/current}\nlinked: []\ncode: [../src/**]\n",
            "repository: {alias: current, source: github:example-org/current}\nlinked: []\ntests: [src/**, src/**]\n",
            "repository: {alias: current, source: github:example-org/current}\nlinked: []\nhub_degree: 0\n",
            "repository: {alias: current, source: github:example-org/current}\nlinked: []\nhub_degree: many\n",
            "repository: [\n",
        ):
            with self.subTest(content=content):
                self.write("why/repository.yaml", content)
                self.verdict(1, "FAIL")

    def test_hub_degree_is_accepted(self) -> None:
        self.write(
            "why/repository.yaml",
            "repository: {alias: current, source: github:example-org/current}\nlinked: []\nhub_degree: 13\n",
        )
        self.verdict(0)

    def test_local_links_and_anchors_resolve(self) -> None:
        self.write(
            "docs/README.md",
            "".join(DOCS_README),
        )
        self.write("docs/Next Page.md", 'Heading\n=======\n\n## Heading\n\n<a name="marker"></a>\n')
        self.write("LICENSE", "License text.\n")
        self.verdict(0)

    def test_missing_local_destinations_fail_even_without_declaration(self) -> None:
        self.write("README.md", "# Present\n\n[Broken](absent.md) [Missing](#absent) [Outside](../outside.md)\n")
        self.verdict(1, "missing local target 'absent.md'", "missing anchor '#absent'", "missing local target '../outside.md'")

    def test_ignored_files_and_symlink_targets_are_outside_snapshot(self) -> None:
        self.write(".gitignore", "generated.md\n")
        self.write("generated.md", "[Missing](missing.md)\n")
        self.write("README.md", "See [generated](generated.md) and [symlink](alias.md).\n")
        (self.root / "alias.md").symlink_to("README.md")
        self.verdict(1, "missing local target 'generated.md'", "missing local target 'alias.md'")

    def test_fenced_examples_and_empty_draft_destinations_are_ignored(self) -> None:
        self.declare()
        self.write(
            "README.md",
            "".join(FENCED_README),
        )
        self.verdict(0)

    def test_invalid_yaml_among_valid_files_is_named(self) -> None:
        self.declare()
        self.write("why/requirements/REQ-0001.yaml", "id: REQ-0001\n")
        self.write("why/requirements/REQ-0002.yaml", "a: [\n")
        self.write("why/requirements/REQ-0003.yaml", "id: REQ-0003\n")
        self.verdict(2, "ERROR: why/requirements/REQ-0002.yaml: yq could not parse YAML")

    def test_multi_document_and_duplicate_key_files_are_named(self) -> None:
        self.declare()
        self.write("why/requirements/REQ-0001.yaml", "id: REQ-0001\n")
        self.write("why/decisions/DEC-0001.yaml", "a: 1\n---\nb: 2\n")
        self.verdict(2, "ERROR: why/decisions/DEC-0001.yaml: expected one YAML document with unique keys")
        self.write("why/decisions/DEC-0001.yaml", "a: 1\na: 2\n")
        self.verdict(2, "ERROR: why/decisions/DEC-0001.yaml: expected one YAML document with unique keys")

    def test_artifact_text_is_checked_for_aliases(self) -> None:
        self.declare()
        self.write("why/requirements/REQ-0001.yaml", "text: see shared:DEC-0001\n")
        self.verdict(1, "undeclared Why alias shared")

    def test_missing_tools_are_errors(self) -> None:
        self.verdict(2, "ERROR: missing file or tool: git", env=dict(self.env, PATH=""))


if __name__ == "__main__":
    _ = unittest.main()
