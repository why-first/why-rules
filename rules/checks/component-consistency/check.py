"""Verify component ownership of code files, Rust dependencies between components and requirement areas."""

import fnmatch
import json
import os
import re
import subprocess
import sys
import tomllib
from collections.abc import Collection, Iterable, Mapping
from pathlib import Path, PurePath, PurePosixPath
from typing import cast

type Artifact = dict[str, object]
type Edge = tuple[str, PurePath, str]

sys.dont_write_bytecode = True  # Imported rule resources must remain immutable.

REPOSITORY_FILE = Path("why/repository.yaml")
TEST_DIRECTORIES = {"tests", "__tests__"}
TEST_PATTERNS = ("tests.rs", "*_test.rs", "*_tests.rs", "*.test.*", "*.spec.*")
EMBED = re.compile(r'include_(?:str|bytes)!\(\s*"([^"]+)"\s*\)')
MIGRATE = re.compile(r'sqlx::migrate!\(\s*(?:"([^"]*)")?\s*\)')
REEXPORT = re.compile(r"pub use (\w+)::(\{[^}]*\}|\w+);")
TEST_CONFIGURATION = re.compile(r"^#\[cfg\([^\]]*\btest\b", re.MULTILINE)


class FailError(Exception):
    """A verdict about the repository, never a technical failure."""


def as_dict(value: object) -> Artifact:
    return cast("Artifact", value) if isinstance(value, dict) else {}


def find_all(pattern: str | re.Pattern[str], text: str, flags: int = 0) -> list[str]:
    return cast("list[str]", re.findall(pattern, text, flags))


def load_yaml_batch(paths: list[Path]) -> dict[Path, Artifact]:
    if not paths:
        return {}
    result = subprocess.run(
        ["yq", "-o=json", "-I=0", '{"path": filename, "document": .}', *(str(path) for path in paths)],
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(f"yq failed: {os.fsdecode(result.stderr).strip()}")
    documents: dict[Path, Artifact] = {}
    for line in result.stdout.splitlines():
        entry = cast("Artifact", json.loads(line))
        path = Path(cast("str", entry["path"]))
        document = entry["document"]
        if not isinstance(document, dict):
            raise TypeError(f"{path} is not a YAML mapping")
        if path in documents:
            raise ValueError(f"{path} contains more than one YAML document")
        documents[path] = cast("Artifact", document)
    for path in paths:
        if path not in documents:
            raise ValueError(f"{path} contains no YAML document")
    return documents


def glob_regex(pattern: str) -> re.Pattern[str]:
    """** crosses directories, * and ? stay within one path segment."""
    out, index = "", 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            out, index = out + "(?:.*/)?", index + 3
        elif pattern.startswith("**", index):
            out, index = out + ".*", index + 2
        elif pattern[index] == "*":
            out, index = out + "[^/]*", index + 1
        elif pattern[index] == "?":
            out, index = out + "[^/]", index + 1
        else:
            out, index = out + re.escape(pattern[index]), index + 1
    return re.compile(out + "$")


def static_root(pattern: str) -> str:
    """The directory a glob pattern starts in: its leading segments without wildcards."""
    parts: list[str] = []
    for part in pattern.split("/")[:-1]:
        if any(character in part for character in "*?"):
            break
        parts.append(part)
    return "/".join(parts) or "."


def parse_roots(root: Path, patterns: Iterable[str]) -> list[PurePosixPath]:
    roots: list[PurePosixPath] = []
    for entry in dict.fromkeys(static_root(pattern) for pattern in patterns):
        path = PurePosixPath(entry)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError(f"source root must be relative and stay inside the repository: {entry}")
        if not (root / path).is_dir():
            raise ValueError(f"source root is not a directory: {entry}")
        roots.append(path)
    return roots


def is_test_file(relative: PurePath) -> bool:
    return bool(TEST_DIRECTORIES & set(relative.parts[:-1])) or any(fnmatch.fnmatch(relative.name, pattern) for pattern in TEST_PATTERNS)


def source_files(
    root: Path, source_roots: Iterable[PurePath], code: Collection[re.Pattern[str]] = (), tests: Collection[re.Pattern[str]] = ()
) -> dict[str, PurePath]:
    """Map each non-test code file to the last source root it qualifies for."""
    listing = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=root, capture_output=True, check=False
    )
    if listing.returncode:
        raise RuntimeError(f"git could not list the repository files: {os.fsdecode(listing.stderr).strip()}")
    candidates: list[PurePosixPath] = []
    for relative in {os.fsdecode(name) for name in listing.stdout.split(b"\0") if name}:
        if (code and not any(expression.match(relative) for expression in code)) or any(expression.match(relative) for expression in tests):
            continue
        path = PurePosixPath(relative)
        if (root / path).is_file():
            candidates.append(path)
    candidates.sort()
    files: dict[str, PurePath] = {}
    for source_root in source_roots:
        for path in candidates:
            if path.is_relative_to(source_root) and (tests or not is_test_file(path.relative_to(source_root))):
                files[path.as_posix()] = source_root
    return files


def production_text(path: Path) -> str:
    """The Rust source without the code behind its first test configuration attribute."""
    return TEST_CONFIGURATION.split(path.read_text(encoding="utf-8"), maxsplit=1)[0]


def crate_directory(root: Path, path: Path) -> Path:
    for directory in [path.parent, *path.parent.parents]:
        if (directory / "Cargo.toml").is_file() or directory == root:
            return directory
    return root


def embedding_targets(root: Path, relative: str, text: str) -> tuple[list[Path], list[str]]:
    """The files one Rust source embeds, and errors for migration directories that do not exist."""
    path = root / relative
    targets = [(path.parent / target).resolve() for target in find_all(EMBED, text)]
    errors: list[str] = []
    for argument in find_all(MIGRATE, text):
        migrations = (crate_directory(root, path) / (argument or "migrations")).resolve()
        if migrations.is_dir():
            targets += sorted(migrations.rglob("*.sql"))
        else:
            shown = migrations.relative_to(root) if migrations.is_relative_to(root) else migrations
            errors.append(f"{relative}: embeds missing migrations directory {shown}")
    return targets, errors


def embedded_files(root: Path, files: Iterable[str]) -> tuple[set[str], list[str]]:
    """Files the Rust sources embed at compile time, and errors for embeddings that do not resolve."""
    embedded: set[str] = set()
    errors: list[str] = []
    for relative in sorted(files):
        if not relative.endswith(".rs"):
            continue
        targets, errors_found = embedding_targets(root, relative, production_text(root / relative))
        errors += errors_found
        for target in targets:
            if not target.is_relative_to(root):
                errors.append(f"{relative}: embeds a file outside the repository: {target}")
            elif not target.is_file():
                errors.append(f"{relative}: embeds missing file {target.relative_to(root)}")
            else:
                embedded.add(target.relative_to(root).as_posix())
    return embedded, errors


def module_of(relative: str, source_root: PurePath) -> str:
    return PurePosixPath(relative).relative_to(source_root).with_suffix("").parts[0]


def library_name(root: Path, source_root: PurePath) -> str | None:
    """The library crate name from the Cargo manifest above the source root, or None."""
    manifest = crate_directory(root, root / source_root / "x") / "Cargo.toml"
    if not manifest.is_file():
        return None
    data = cast("Artifact", tomllib.loads(manifest.read_text(encoding="utf-8")))
    library = as_dict(data.get("lib")).get("name")
    if library:
        return str(library)
    return str(as_dict(data.get("package")).get("name", "")).replace("-", "_") or None


def root_reexports(root: Path, source_root: PurePath) -> dict[str, str]:
    """Map each item that lib.rs re-exports to the module that defines it."""
    library = root / source_root / "lib.rs"
    items: dict[str, str] = {}
    if library.is_file():
        for module, names in cast("list[tuple[str, str]]", re.findall(REEXPORT, library.read_text(encoding="utf-8"))):
            items.update(dict.fromkeys(find_all(r"\w+", names), module))
    return items


def references(text: str, prefix: str) -> set[str]:
    names = set(find_all(rf"\b{prefix}::(\w+)", text))
    for group in find_all(rf"use {prefix}::\{{(.*?)\}};", text, re.DOTALL):
        flat = re.sub(r"\{[^{}]*\}", "", group)
        names |= {re.split(r"::|\s", part.strip())[0] for part in flat.split(",") if part.strip()}
    return names


def observed_dependencies(root: Path, files: Mapping[str, PurePath]) -> set[Edge]:
    """Edges (source file, source root, target module) from non-test Rust code."""
    rust = {relative: source_root for relative, source_root in files.items() if relative.endswith(".rs")}
    edges: set[Edge] = set()
    for source_root in set(rust.values()):
        own = {relative for relative, other in rust.items() if other == source_root}
        modules = {module_of(relative, source_root) for relative in own}
        reexports = root_reexports(root, source_root)
        library = library_name(root, source_root)
        for relative in sorted(own):
            text = production_text(root / relative)
            names = references(text, "crate")
            if library and PurePosixPath(relative).parent == source_root and PurePosixPath(relative).name == "main.rs":
                names |= references(text, library)
            for name in names:
                target = reexports.get(name, name)
                if target in modules and target != module_of(relative, source_root):
                    edges.add((relative, source_root, target))
    return edges


def mutual_pairs(graph: Mapping[str, Collection[str]]) -> list[tuple[str, str]]:
    """Pairs of components that depend on each other."""
    return sorted((a, b) for a in graph for b in graph[a] if a < b and a in graph.get(b, ()))


def check_areas(requirements: Mapping[str, Artifact]) -> list[str]:
    return [
        f"{identifier}: requirement has no area"
        for identifier, requirement in requirements.items()
        if not str(requirement.get("area", "")).strip()
    ]


def check_ownership(components: Mapping[str, Artifact], compiled: set[str], root: Path) -> tuple[dict[str, str], list[str]]:
    errors: list[str] = []
    owner: dict[str, str] = {}
    for identifier, component in components.items():
        for path in cast("list[str]", component["files"]):
            if path in owner:
                errors.append(f"{path}: assigned to both {owner[path]} and {identifier}")
            owner[path] = identifier
            if not (root / path).is_file():
                errors.append(f"{identifier}: file does not exist: {path}")
    errors += [f"{path}: compiled file belongs to no component" for path in sorted(compiled - set(owner))]
    errors += [f"{path}: assigned to {owner[path]} but not part of the compiled product" for path in sorted(set(owner) - compiled)]
    return owner, errors


def check_dependencies(
    components: Mapping[str, Artifact], owner: Mapping[str, str], files: Mapping[str, PurePath], edges: Iterable[Edge]
) -> tuple[list[str], list[str]]:
    """Compare declared and observed dependencies for components that own Rust modules."""
    errors: list[str] = []
    module_owner: dict[tuple[PurePath, str], str] = {}
    for relative, source_root in files.items():
        if relative.endswith(".rs") and relative in owner:
            module_owner[(source_root, module_of(relative, source_root))] = owner[relative]
    checked = {owner[relative] for relative in files if relative.endswith(".rs") and relative in owner}
    found: dict[str, dict[str, list[str]]] = {identifier: {} for identifier in components}
    for source, source_root, target in sorted(edges):
        origin, destination = owner.get(source), module_owner.get((source_root, target))
        if origin and destination and origin != destination:
            found[origin].setdefault(destination, []).append(f"{PurePosixPath(source).name} uses {target}")
    for identifier in sorted(checked):
        declared = set(cast("list[str]", components[identifier]["depends_on"]))
        if identifier in declared:
            errors.append(f"{identifier}: depends on itself")
        errors.extend(
            f"{identifier}: undeclared dependency on {missing} ({found[identifier][missing][0]})"
            for missing in sorted(set(found[identifier]) - declared)
        )
        errors.extend(
            f"{identifier}: declared dependency on {stale} is not used by any source file"
            for stale in sorted((declared & checked) - set(found[identifier]) - {identifier})
        )
    notes = [" <-> ".join(pair) for pair in mutual_pairs({k: set(v) for k, v in found.items()})]
    return errors, notes


def check(
    root: Path, source_roots: Iterable[PurePath], code: Collection[re.Pattern[str]] = (), tests: Collection[re.Pattern[str]] = ()
) -> tuple[dict[str, Artifact], dict[str, Artifact], list[str], list[str]]:
    root = root.resolve()
    requirement_paths = sorted((root / "why/requirements").glob("REQ-*.yaml"))
    component_paths = sorted((root / "why/components").glob("COMP-*.yaml"))
    documents = load_yaml_batch(requirement_paths + component_paths)
    requirements = {path.stem: documents[path] for path in requirement_paths}
    components = {path.stem: documents[path] for path in component_paths}
    files = source_files(root, source_roots, code, tests)
    embedded, errors = embedded_files(root, files)
    owner, ownership_errors = check_ownership(components, set(files) | embedded, root)
    dependency_errors, notes = check_dependencies(components, owner, files, observed_dependencies(root, files))
    return requirements, components, errors + check_areas(requirements) + ownership_errors + dependency_errors, notes


def main() -> None:
    root = Path.cwd().resolve()
    repository_file = root / REPOSITORY_FILE
    declaration = load_yaml_batch([repository_file])[repository_file] if repository_file.is_file() else {}
    patterns = cast("list[str]", declaration.get("code", []))
    source_roots = parse_roots(root, patterns)
    if not source_roots:
        print("PASS: no code patterns declared in why/repository.yaml")
        return
    code = [glob_regex(pattern) for pattern in patterns]
    tests = [glob_regex(pattern) for pattern in cast("list[str]", declaration.get("tests", []))]
    requirements, components, errors, notes = check(root, source_roots, code, tests)
    if errors:
        raise FailError("\n".join(errors))
    for note in notes:
        print(f"NOTE: mutual dependency {note}")
    print(f"PASS: {len(components)} components cover every compiled file exactly once and {len(requirements)} requirements carry an area")


if __name__ == "__main__":
    try:
        main()
    except FailError as error:  # A verdict about the repository.
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
    except Exception as error:  # A crash is a technical failure, never a FAIL verdict.
        print(f"ERROR: {type(error).__name__}: {error}", file=sys.stderr)
        raise SystemExit(2) from error
