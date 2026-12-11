"""Check that active requirements are cited by @verifies markers in test files or exempted."""

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import cast

sys.dont_write_bytecode = True  # Imported rule resources must remain immutable.

REPOSITORY_FILE = Path("why/repository.yaml")
MARKER = re.compile(r"@verifies\s+((?:REQ-[0-9]{4}[,\s]*)+)")
CODE_SUFFIXES = {".rs", ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".kt", ".java", ".go", ".cs", ".rb", ".php", ".swift", ".scala", ".sh"}
TEST_DIRECTORIES = {"test", "tests", "__tests__", "spec", "specs"}
TEST_NAME = re.compile(r"(^test_|_test\.|Tests?\.|\.(test|spec)\.)")


def load_yaml_batch(paths: list[Path]) -> dict[Path, bytes]:
    if not paths:
        return {}
    result = subprocess.run(["yq", "-o=json", "-I=0", "(fileIndex, .)", *paths], capture_output=True, check=False)
    if result.returncode:
        return {}
    lines = result.stdout.splitlines()
    documents: dict[Path, list[bytes]] = {path: [] for path in paths}
    for index, document in zip(lines[::2], lines[1::2], strict=True):
        documents[paths[int(index)]].append(document)
    return {path: b"\n".join(parts) or b"null" for path, parts in documents.items()}


def load_yaml(path: Path, data: bytes | None) -> dict[str, object]:
    if data is None:
        result = subprocess.run(["yq", "-o=json", "-I=0", ".", "-"], input=path.read_bytes(), capture_output=True, check=False)
        if result.returncode:
            raise RuntimeError(f"{path}: yq could not parse YAML")
        data = result.stdout
    try:
        document = cast("object", json.loads(data))
    except json.JSONDecodeError as error:
        raise json.JSONDecodeError(f"{path}: {error.msg}", error.doc, error.pos) from None
    return cast("dict[str, object]", document) if isinstance(document, dict) else {}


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


def repository_files() -> list[Path]:
    listing = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], capture_output=True, check=True)
    return sorted({Path(name.decode()) for name in listing.stdout.split(b"\0") if name})


def test_files(files: list[Path], declared: object) -> tuple[list[Path], bool]:
    """The declared test files, or the conventional ones, and whether the declaration was used."""
    patterns = [str(pattern) for pattern in cast("list[object]", declared)] if isinstance(declared, list) and declared else []
    if patterns:
        expressions = [glob_regex(pattern) for pattern in patterns]
        return [f for f in files if any(e.match(f.as_posix()) for e in expressions)], True
    conventional = [
        f
        for f in files
        if f.suffix in CODE_SUFFIXES and (TEST_NAME.search(f.name) or any(part.lower() in TEST_DIRECTORIES for part in f.parts[:-1]))
    ]
    return conventional, False


def citations(paths: list[Path]) -> dict[str, list[str]]:
    cited: dict[str, list[str]] = {}
    for path in paths:
        if not path.is_file():
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(lines, 1):
            for group in cast("list[str]", MARKER.findall(line)):
                for identifier in cast("list[str]", re.findall(r"REQ-[0-9]{4}", group)):
                    cited.setdefault(identifier, []).append(f"{path}:{number}")
    return cited


def check() -> tuple[list[str], list[str], int]:
    directory = Path("why/requirements")
    requirement_paths = sorted(directory.glob("REQ-*.yaml")) if directory.is_dir() else []
    if not requirement_paths:
        return [], [], 0
    has_repository_file = REPOSITORY_FILE.is_file()
    yaml_paths = [*requirement_paths, REPOSITORY_FILE] if has_repository_file else requirement_paths
    documents = load_yaml_batch(yaml_paths)
    requirements = {path.stem: load_yaml(path, documents.get(path)) for path in requirement_paths}
    files = repository_files()
    declaration = load_yaml(REPOSITORY_FILE, documents.get(REPOSITORY_FILE)) if has_repository_file else {}
    paths, declared = test_files(files, declaration.get("tests"))
    cited = citations(paths)
    errors = [
        f"{where}: cites unknown requirement {identifier}"
        for identifier, places in sorted(cited.items())
        if identifier not in requirements
        for where in places[:1]
    ]
    for identifier, requirement in requirements.items():
        if requirement.get("obsolete"):
            continue
        exempt = bool(requirement.get("test_exemption"))
        if identifier in cited and exempt:
            errors.append(f"{identifier}: cited by {cited[identifier][0]} and also exempted")
        elif identifier not in cited and not exempt:
            errors.append(f"{identifier}: neither cited by a test nor exempted")
    notes = [] if declared else ["no tests patterns declared in why/repository.yaml; test files found by convention"]
    return errors, notes, len(requirements)


def main() -> int:
    errors, notes, count = check()
    for note in notes:
        print(f"NOTE: {note}")
    if errors:
        print("FAIL: " + "\n".join(errors), file=sys.stderr)
        return 1
    print(f"PASS: {count} requirements are cited by a test or exempted")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:  # A crash is a technical failure, never a FAIL verdict.
        print(f"ERROR: {type(error).__name__}: {error}", file=sys.stderr)
        raise SystemExit(2) from error
