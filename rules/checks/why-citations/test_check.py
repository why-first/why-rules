"""Offline tests for the Why citations rule."""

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
REQUIREMENT = "id: REQ-0001\nname: Name\ndescription: A condition.\nrationale: A reason.\n"


@final
class WhyCitationsTest(unittest.TestCase):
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

    def requirement(self, number: int = 1, extra: str = "") -> None:
        self.write(f"why/requirements/REQ-{number:04d}.yaml", REQUIREMENT.replace("0001", f"{number:04d}") + extra)

    def verdict(self, code: int, *messages: str) -> None:
        result = subprocess.run([sys.executable, str(CHECK)], cwd=self.root, env=self.env, capture_output=True, text=True, check=False)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, code, output)
        for message in messages:
            self.assertIn(message, output)

    def test_cited_requirement_passes_in_any_comment_syntax(self) -> None:
        self.requirement()
        self.requirement(2)
        self.write("tests/a_test.rs", "// @verifies REQ-0001\n")
        self.write("tests/test_b.py", "# @verifies REQ-0002\n")
        self.verdict(0, "PASS")

    def test_several_ids_in_one_marker(self) -> None:
        self.requirement()
        self.requirement(2)
        self.write("tests/a_test.rs", "/* @verifies REQ-0001, REQ-0002 */\n")
        self.verdict(0, "PASS")

    def test_plain_mention_is_no_citation(self) -> None:
        self.requirement()
        self.write("tests/a_test.rs", "// REQ-0001\n")
        self.verdict(1, "REQ-0001: neither cited")

    def test_exempted_requirement_passes_and_both_fail(self) -> None:
        self.requirement(1, "test_exemption: Checked elsewhere.\n")
        self.verdict(0)
        self.write("tests/a_test.rs", "// @verifies REQ-0001\n")
        self.verdict(1, "also exempted")

    def test_unknown_citation_fails(self) -> None:
        self.requirement(1, "test_exemption: Checked elsewhere.\n")
        self.write("tests/a_test.rs", "// @verifies REQ-0009\n")
        self.verdict(1, "unknown requirement REQ-0009")

    def test_obsolete_requirement_is_excluded(self) -> None:
        self.requirement(1, "obsolete: true\n")
        self.verdict(0)

    def test_declared_patterns_are_authoritative(self) -> None:
        self.requirement()
        self.write(
            "why/repository.yaml", "repository: {alias: current, source: github:example-org/current}\nlinked: []\ntests: [examples/**]\n"
        )
        self.write("tests/a_test.rs", "// @verifies REQ-0001\n")
        self.verdict(1, "neither cited")
        self.write("examples/case.yaml", "# @verifies REQ-0001\n")
        self.verdict(0, "PASS")

    def test_convention_is_a_fallback_and_says_so(self) -> None:
        self.requirement()
        self.write("src/tests/test_x.py", "# @verifies REQ-0001\n")
        self.verdict(0, "NOTE", "by convention")

    def test_without_requirements_passes(self) -> None:
        self.verdict(0, "PASS")

    def test_invalid_yaml_among_valid_requirements_names_the_file(self) -> None:
        self.requirement()
        self.requirement(3)
        for invalid, message in (("[malformed", "yq could not parse YAML"), ("a: 1\n---\nb: 2\n", "Extra data")):
            with self.subTest(invalid=invalid):
                self.write("why/requirements/REQ-0002.yaml", invalid)
                self.verdict(2, f"why/requirements/REQ-0002.yaml: {message}")


if __name__ == "__main__":
    _ = unittest.main()
