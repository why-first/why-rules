"""Check that the artifacts in the consumer's Why stay current and small."""

import json
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import cast

WHY = Path("why")
SIZE_EXCEPTIONS = Path(".please/why-size-exceptions.txt")
SIZES = {
    "requirements": (("description",), 300),
    "decisions": (("context", "decision", "rationale"), 600),
    "components": (("purpose", "scope", "out_of_scope", "must_not"), 300),
}
ADVICE = """Do not rephrase to get below the limit: check whether it holds more than one requirement, decision or responsibility, \
and split it if so. A new exception needs the maintainer's consent."""
ENTRY = re.compile(r"(?P<identifier>\S+)\s+(?P<limit>[1-9][0-9]*00)\s+(?P<reason>\S.*)")
FOLDERS = ("requirements", "decisions", "components")
COLOR_DIGITS = {6, 8}

DECISION = re.compile(r"(?<![\w:-])DEC-[0-9]{4}(?![\w-])")
URL = re.compile(r"https?://[^\s<>()\[\]\"']+")
FENCE = re.compile(r"^[ \t>]*(`{3,}|~{3,})")
INLINE_CODE = re.compile(r"(?<!`)(`+)(?!`)(?:(?!\n[ \t]*\n).)+?(?<!`)\1(?!`)", re.DOTALL)
ISSUE_LINK = re.compile(r"https?://(?:www\.)?github\.com/[\w.-]+/[\w.-]+/(?:issues|pull|pulls)/[0-9]+")
ISSUE_NUMBER = re.compile(
    r""" (?<![\w&#/.=?%-]) (?<!\]\() (?<!\]:\ )                                    # not a link fragment or entity
    (?:[A-Za-z0-9][A-Za-z0-9-]*/(?![\w.-]*\.(?:md|markdown|html|yaml|json)\#)[\w.-]+)?  # owner/repo
    \#(?P<number>[1-9][0-9]*)(?![\w-]) """,
    re.VERBOSE,
)

type Artifact = dict[str, object]


def as_dict(value: object) -> Artifact:
    return cast("Artifact", value) if isinstance(value, dict) else {}


def as_list(value: object) -> list[object]:
    return cast("list[object]", value) if isinstance(value, list) else []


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


def load_yaml(path: Path, data: bytes | None) -> Artifact:
    if data is None:
        result = subprocess.run(["yq", "-o=json", "-I=0", ".", "-"], input=path.read_bytes(), capture_output=True, check=False)
        if result.returncode:
            raise RuntimeError(f"{path}: yq could not parse YAML")
        data = result.stdout
    try:
        return as_dict(cast("object", json.loads(data)))
    except ValueError:
        raise ValueError(f"{path}: expected a single YAML document") from None


def load_artifacts() -> dict[str, dict[Path, Artifact]]:
    paths = {folder: sorted((WHY / folder).glob("*.yaml")) for folder in FOLDERS}
    paths["contracts"] = sorted(WHY.glob("contracts/*/api.yaml"))
    documents = load_yaml_batch([path for found in paths.values() for path in found])
    return {folder: {path: load_yaml(path, documents.get(path)) for path in found} for folder, found in paths.items()}


def strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    for item in [*as_dict(value).values(), *as_list(value)]:
        yield from strings(item)


def contract_documents(indices: dict[Path, Artifact]) -> dict[Path, str]:
    paths = {
        index.parent / str(as_dict(contract)["document"])
        for index, artifact in indices.items()
        for contract in as_list(artifact.get("contracts"))
        if "document" in as_dict(contract)
    }
    return {path: path.read_text(encoding="utf-8") for path in sorted(paths) if path.suffix == ".md" and path.is_file()}


def texts(artifacts: dict[str, dict[Path, Artifact]]) -> dict[Path, tuple[str, list[str]]]:
    """The folder and the text of every artifact and contract document; obsolete requirements are history."""
    found = {
        path: (folder, list(strings(artifact)))
        for folder, entries in artifacts.items()
        for path, artifact in entries.items()
        if not (folder == "requirements" and artifact.get("obsolete"))
    }
    documents = contract_documents(artifacts["contracts"])
    return found | {path: ("contracts", [text]) for path, text in documents.items()}


def replaced_decisions(decisions: dict[Path, Artifact]) -> dict[str, list[str]]:
    replaced: dict[str, list[str]] = {}
    for path, decision in decisions.items():
        for earlier in as_list(decision.get("supersedes")):
            if earlier != path.stem:
                replaced.setdefault(str(earlier), []).append(path.stem)
    return replaced


def check_replaced(path: Path, parts: list[str], replaced: dict[str, list[str]]) -> Iterator[str]:
    cited = {identifier for part in parts for identifier in cast("list[str]", DECISION.findall(URL.sub(" ", part)))}
    for identifier in sorted(cited & replaced.keys()):
        yield f"{path}: cites {identifier}, which is replaced by {', '.join(replaced[identifier])}"


def prose(text: str) -> str:
    """The text without fenced and inline code."""
    lines: list[str] = []
    fence = ""
    for line in text.splitlines():
        match = FENCE.match(line)
        marker = match.group(1) if match else ""
        if fence:
            if marker.startswith(fence) and match and not line[match.end() :].strip():
                fence = ""
            lines.append("")
        elif marker:
            fence = marker
            lines.append("")
        else:
            lines.append(line)
    return INLINE_CODE.sub(" ", "\n".join(lines))


def issue_references(text: str) -> Iterator[str]:
    visible = prose(text)
    yield from cast("list[str]", ISSUE_LINK.findall(visible))
    for match in ISSUE_NUMBER.finditer(URL.sub(" ", visible)):
        if len(match["number"]) not in COLOR_DIGITS:
            yield match[0]


def check_issue_references(path: Path, parts: list[str]) -> Iterator[str]:
    for reference in dict.fromkeys(reference for part in parts for reference in issue_references(part)):
        yield f"{path}: refers to the issue or pull request {reference}"


def size_exceptions(errors: list[str]) -> dict[str, int]:
    """The listed artifacts and their own limits; a line that is no entry is an error."""
    exceptions: dict[str, int] = {}
    if not SIZE_EXCEPTIONS.exists():
        return exceptions
    for number, line in enumerate(SIZE_EXCEPTIONS.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.strip().startswith("#"):
            continue
        entry = ENTRY.fullmatch(line.strip())
        if not entry:
            errors.append(f"{SIZE_EXCEPTIONS}:{number}: expected an ID, a limit in full hundreds and a reason")
        elif entry["identifier"] in exceptions:
            errors.append(f"{SIZE_EXCEPTIONS}:{number}: {entry['identifier']} is listed twice")
        else:
            exceptions[entry["identifier"]] = int(entry["limit"])
    return exceptions


def check_sizes(artifacts: dict[str, dict[Path, Artifact]], replaced: dict[str, list[str]]) -> Iterator[str]:
    errors: list[str] = []
    exceptions = size_exceptions(errors)
    yield from errors
    unbounded: dict[str, str] = {}
    for folder, (fields, limit) in SIZES.items():
        for path, artifact in artifacts[folder].items():
            identifier = path.stem
            count = sum(len(text.split()) for name in fields for text in strings(artifact.get(name)))
            if folder == "requirements" and artifact.get("obsolete"):
                unbounded[identifier] = "is obsolete"
            elif identifier in replaced:
                unbounded[identifier] = "is replaced"
            elif count <= limit:
                unbounded[identifier] = f"is within {limit} words"
            elif identifier not in exceptions:
                yield f"{path}: {identifier} has {count} words, the limit is {limit}. {ADVICE}"
            elif count > exceptions[identifier]:
                yield f"{path}: {identifier} has {count} words, its exception allows {exceptions[identifier]}. {ADVICE}"
    known = {path.stem for folder in SIZES for path in artifacts[folder]}
    for identifier in exceptions:
        reason = unbounded.get(identifier) if identifier in known else "is not a requirement, decision or component"
        if reason:
            yield f"{SIZE_EXCEPTIONS}: {identifier} {reason}, remove the entry"


def check() -> tuple[list[str], int]:
    if not WHY.is_dir():
        return [], 0
    artifacts = load_artifacts()
    replaced = replaced_decisions(artifacts["decisions"])
    errors: list[str] = []
    for path, (folder, parts) in texts(artifacts).items():
        if folder != "decisions":
            errors.extend(check_replaced(path, parts, replaced))
        errors.extend(check_issue_references(path, parts))
    errors.extend(check_sizes(artifacts, replaced))
    return errors, sum(len(entries) for entries in artifacts.values())


def main() -> int:
    errors, count = check()
    if errors:
        for error in errors:
            print(f"FAIL: {error}", file=sys.stderr)
        return 1
    print(f"PASS: {count} Why artifacts are current and small")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:  # A crash is a technical failure, never a FAIL verdict.
        print(f"ERROR: {type(error).__name__}: {error}", file=sys.stderr)
        raise SystemExit(2) from error
