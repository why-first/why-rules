"""The component consistency check judges ownership, Rust dependencies and requirement areas and reports crashes as exit 2."""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Collection, Iterable
from pathlib import Path, PurePath
from typing import Protocol, cast, final, override
from unittest.mock import patch

type Artifact = dict[str, object]


class ComponentCheck(Protocol):
    def references(self, text: str, prefix: str) -> set[str]: ...

    def mutual_pairs(self, graph: dict[str, set[str]]) -> list[tuple[str, str]]: ...

    def is_test_file(self, relative: PurePath) -> bool: ...

    def static_root(self, pattern: str) -> str: ...

    def glob_regex(self, pattern: str) -> re.Pattern[str]: ...

    def source_files(self, root: Path, source_roots: Iterable[PurePath], code: Collection[re.Pattern[str]]) -> dict[str, PurePath]: ...

    def check(
        self, root: Path, source_roots: Iterable[PurePath]
    ) -> tuple[dict[str, Artifact], dict[str, Artifact], list[str], list[str]]: ...


def load_module(name: str, path: Path) -> object:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SCRIPT = Path(__file__).resolve().with_name("check.py")
check = cast("ComponentCheck", load_module("component_check", SCRIPT))


def component(identifier: str, files: Iterable[str], depends_on: Iterable[str] = ()) -> Artifact:
    return {"id": identifier, "name": identifier, "files": list(files), "depends_on": list(depends_on)}


def git_environment() -> dict[str, str]:
    env = os.environ.copy()
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR"):
        _ = env.pop(name, None)
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    return env


def git(root: Path, *args: str) -> None:
    _ = subprocess.run(["git", *args], cwd=root, env=git_environment(), check=True)


class GraphTests(unittest.TestCase):
    def test_references_read_paths_and_use_groups(self) -> None:
        text = "use crate::{config::{self, Check}, limits::*, planner};\nlet x = crate::report::Item;"
        self.assertEqual(check.references(text, "crate"), {"config", "limits", "planner", "report"})

    def test_mutual_pairs_list_each_pair_once(self) -> None:
        graph: dict[str, set[str]] = {"A": {"B", "C"}, "B": {"A"}, "C": set()}
        self.assertEqual(check.mutual_pairs(graph), [("A", "B")])

    def test_test_files_follow_conventions(self) -> None:
        tests = ["tests/a.rs", "src/tests.rs", "src/a_test.rs", "web/__tests__/a.ts", "web/a.test.ts", "web/a.spec.tsx"]
        for name in tests:
            self.assertTrue(check.is_test_file(Path(name)), name)
        for name in ["src/a.rs", "web/a.ts", "web/contest.ts"]:
            self.assertFalse(check.is_test_file(Path(name)), name)


@unittest.skipUnless(shutil.which("yq"), "yq is required to read YAML")
@final
class RepositoryTests(unittest.TestCase):
    root: Path = Path()

    @override
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        _ = cast("object", self.enterContext(patch.dict(os.environ, git_environment(), clear=True)))
        git(self.root, "init", "--quiet", "--template=")
        self.file("Cargo.toml", '[package]\nname = "demo-app"\n')
        self.file("src/lib.rs", "pub mod a;\npub mod b;\n")
        self.file("src/a.rs", "use crate::b;\n")
        self.file("src/b.rs", "")
        self.write(component("COMP-0001", ["src/lib.rs", "src/a.rs"], ["COMP-0002"]))
        self.write(component("COMP-0002", ["src/b.rs"]))
        self.write(requirement("REQ-0001", "core"), "requirements")

    def file(self, name: str, content: str = "") -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text(content)

    def write(self, value: Artifact, folder: str = "components") -> None:
        self.file(f"why/{folder}/{value['id']}.yaml", json.dumps(value))

    def errors(self, roots: tuple[str, ...] = ("src",)) -> list[str]:
        return check.check(self.root, [Path(root) for root in roots])[2]

    def assert_error(self, *words: str, roots: tuple[str, ...] = ("src",)) -> None:
        errors = self.errors(roots)
        self.assertTrue(any(all(word in error for word in words) for error in errors), errors)

    def test_a_consistent_rust_map_passes(self) -> None:
        self.assertEqual(self.errors(), [])

    def test_a_file_without_component_fails(self) -> None:
        self.file("src/c.rs")
        self.assert_error("src/c.rs", "no component")

    def test_a_file_in_two_components_fails(self) -> None:
        self.write(component("COMP-0002", ["src/b.rs", "src/a.rs"]))
        self.assert_error("assigned to both")

    def test_a_listed_file_outside_the_compiled_product_fails(self) -> None:
        self.file("README.md")
        self.write(component("COMP-0002", ["src/b.rs", "README.md"]))
        self.assert_error("README.md", "not part of the compiled product")

    def test_a_missing_listed_file_fails(self) -> None:
        self.write(component("COMP-0002", ["src/b.rs", "src/gone.rs"]))
        self.assert_error("file does not exist: src/gone.rs")

    def test_an_undeclared_dependency_fails(self) -> None:
        self.write(component("COMP-0001", ["src/lib.rs", "src/a.rs"]))
        self.assert_error("undeclared dependency on COMP-0002")

    def test_a_stale_dependency_fails(self) -> None:
        self.write(component("COMP-0002", ["src/b.rs"], ["COMP-0001"]))
        self.assert_error("not used by any source file")

    def test_a_component_cannot_depend_on_itself(self) -> None:
        self.write(component("COMP-0002", ["src/b.rs"], ["COMP-0002"]))
        self.assert_error("depends on itself")

    def test_test_only_code_does_not_count_as_a_dependency(self) -> None:
        self.file("src/b.rs", "#[cfg(all(test, unix))]\nmod tests { use crate::a; }\n")
        self.assertEqual(self.errors(), [])

    def test_test_files_need_no_component(self) -> None:
        self.file("src/tests.rs", "use crate::a;\n")
        self.file("src/b_test.rs")
        self.assertEqual(self.errors(), [])

    def test_the_binary_depends_on_the_library_by_crate_name(self) -> None:
        self.file("src/main.rs", "use demo_app::a;\n")
        self.write(component("COMP-0003", ["src/main.rs"], ["COMP-0001"]))
        self.assertEqual(self.errors(), [])

    def test_reexported_items_resolve_to_their_module(self) -> None:
        self.file("src/lib.rs", "pub mod a;\npub mod b;\npub use b::Item;\n")
        self.file("src/a.rs", "use crate::Item;\n")
        self.assertEqual(self.errors(), [])

    def test_an_embedded_file_must_belong_to_a_component(self) -> None:
        self.file("why/contracts/text.md")
        self.file("src/b.rs", 'const T: &str = include_str!("../why/contracts/text.md");\n')
        self.assert_error("why/contracts/text.md", "no component")

    def test_an_owned_embedded_file_passes(self) -> None:
        self.file("why/contracts/text.md")
        self.file("src/b.rs", 'const T: &str = include_str!("../why/contracts/text.md");\n')
        self.write(component("COMP-0002", ["src/b.rs", "why/contracts/text.md"]))
        self.assertEqual(self.errors(), [])

    def test_a_missing_embedded_file_fails(self) -> None:
        self.file("src/b.rs", 'const T: &str = include_str!("gone.txt");\n')
        self.assert_error("embeds missing file")

    def test_migrations_are_embedded_by_the_macro(self) -> None:
        self.file("migrations/0001_init.sql")
        self.file("src/b.rs", "static M: Migrator = sqlx::migrate!();\n")
        self.assert_error("migrations/0001_init.sql", "no component")
        self.write(component("COMP-0002", ["src/b.rs", "migrations/0001_init.sql"]))
        self.assertEqual(self.errors(), [])

    def test_embedded_files_of_test_code_are_ignored(self) -> None:
        self.file("src/b.rs", '#[cfg(test)]\nmod tests { const T: &str = include_str!("gone.txt"); }\n')
        self.assertEqual(self.errors(), [])

    def test_mixed_roots_check_ownership_of_typescript_only(self) -> None:
        self.file("web/src/app.ts", "import './util';\n")
        self.file("web/src/util.ts")
        self.file("web/src/app.test.ts")
        self.write(component("COMP-0003", ["web/src/app.ts", "web/src/util.ts"], ["COMP-0001"]))
        self.assertEqual(self.errors(("src", "web/src")), [])
        self.file("web/src/extra.ts")
        self.assert_error("web/src/extra.ts", "no component", roots=("src", "web/src"))

    def test_last_overlapping_source_root_wins(self) -> None:
        self.file("index.html")
        for patterns, rust_root in [
            (("index.html", "src/**"), Path("src")),
            (("src/**", "index.html"), Path()),
        ]:
            roots = [Path(check.static_root(pattern)) for pattern in patterns]
            files = check.source_files(self.root, roots, [check.glob_regex(pattern) for pattern in patterns])
            self.assertEqual(files, {"index.html": Path(), "src/a.rs": rust_root, "src/b.rs": rust_root, "src/lib.rs": rust_root})

    def test_ignored_code_only_counts_when_tracked(self) -> None:
        self.file(".gitignore", "src/generated/\n")
        self.file("src/generated/ignored.rs")
        roots = [Path("src")]
        code = [check.glob_regex("src/**/*.rs")]
        self.assertNotIn("src/generated/ignored.rs", check.source_files(self.root, roots, code))
        git(self.root, "add", "--force", "src/generated/ignored.rs")
        self.assertIn("src/generated/ignored.rs", check.source_files(self.root, roots, code))
        (self.root / "src/generated/ignored.rs").unlink()
        self.assertNotIn("src/generated/ignored.rs", check.source_files(self.root, roots, code))

    def test_invalid_artifact_reports_its_path(self) -> None:
        path = "why/components/COMP-0002.yaml"
        for content in ("files: [", "[]\n", "", "{}\n---\n{}\n"):
            with self.subTest(content=content):
                self.file(path, content)
                with self.assertRaises((RuntimeError, TypeError, ValueError)) as error:
                    _ = self.errors()
                self.assertIn(path, str(error.exception))

    def test_a_requirement_without_area_fails(self) -> None:
        self.write({"id": "REQ-0002", "name": "R"}, "requirements")
        self.assert_error("REQ-0002", "no area")

    def test_a_blank_area_fails(self) -> None:
        self.write(requirement("REQ-0002", "  "), "requirements")
        self.assert_error("REQ-0002", "no area")


def requirement(identifier: str, area: str) -> Artifact:
    return {"id": identifier, "name": "Requirement", "area": area}


@final
class RunTests(unittest.TestCase):
    def run_check(self, root: str, declaration: str | None = None) -> subprocess.CompletedProcess[str]:
        if declaration is not None:
            (Path(root) / "why").mkdir(exist_ok=True)
            _ = (Path(root) / "why/repository.yaml").write_text(
                "repository: {alias: current, source: github:example-org/current}\nlinked: []\n" + declaration, encoding="utf-8"
            )
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT)], cwd=root, env=git_environment(), capture_output=True, text=True, check=False
        )

    def test_no_code_patterns_declared_does_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            for declaration in (None, ""):
                result = self.run_check(directory, declaration)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(result.stdout.startswith("PASS:"))

    @unittest.skipUnless(shutil.which("yq"), "yq is required to read YAML")
    def test_a_violation_fails_with_exit_1(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            git(Path(directory), "init", "--quiet", "--template=")
            (Path(directory) / "src").mkdir()
            _ = (Path(directory) / "src/a.rs").write_text("")
            result = self.run_check(directory, "code: [src/**]\n")
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertTrue(result.stderr.startswith("FAIL:"))

    @unittest.skipUnless(shutil.which("yq"), "yq is required to read YAML")
    def test_declared_patterns_select_code_and_tests(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            git(root, "init", "--quiet", "--template=")
            (root / "src").mkdir()
            _ = (root / "src/a.rs").write_text("")
            _ = (root / "src/notes.txt").write_text("")
            _ = (root / "src/helper_spec.rs").write_text("")
            (root / "why/components").mkdir(parents=True)
            _ = (root / "why/components/COMP-0001.yaml").write_text(json.dumps(component("COMP-0001", ["src/a.rs"])))
            result = self.run_check(directory, "code: ['src/**/*.rs']\ntests: ['src/*_spec.rs']\n")
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_an_invalid_root_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_check(directory, "code: [missing/**]\n")
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertTrue(result.stderr.startswith("ERROR:"))


class PatternTests(unittest.TestCase):
    def test_static_root_is_the_directory_before_the_first_wildcard(self) -> None:
        for pattern, expected in [
            ("src/**", "src"),
            ("web/src/**/*.ts", "web/src"),
            ("**/*.rs", "."),
            ("build.gradle.kts", "."),
            ("src/main.rs", "src"),
        ]:
            self.assertEqual(check.static_root(pattern), expected, pattern)

    def test_globs_cross_directories_only_with_double_stars(self) -> None:
        self.assertTrue(check.glob_regex("src/**/*.rs").match("src/a/b/c.rs"))
        self.assertTrue(check.glob_regex("src/*.rs").match("src/a.rs"))
        self.assertFalse(check.glob_regex("src/*.rs").match("src/a/b.rs"))


if __name__ == "__main__":
    _ = unittest.main()
