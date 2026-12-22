"""Validate artifacts in the consumer's Why against the bundled specification."""

import json
import re
import stat
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast, final

SCHEMAS = Path(__file__).resolve().parent / "schemas"
ARTIFACTS = {
    "requirements": "requirement",
    "decisions": "decision",
    "components": "component",
    "contracts": "contract-index",
}
JSON_TYPES: dict[str, type] = {"object": dict, "array": list, "string": str, "boolean": bool}

SCHEMA_KEYWORDS = frozenset(
    [
        "$schema",
        "$defs",
        "$ref",
        "title",
        "description",
        "examples",
        "type",
        "required",
        "properties",
        "additionalProperties",
        "items",
        "minItems",
        "uniqueItems",
        "minLength",
        "pattern",
        "const",
        "minimum",
        "not",
    ]
)


def as_dict(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value)


def as_list(value: object) -> list[object]:
    return cast("list[object]", value)


def mode(path: Path) -> int:
    try:
        return path.lstat().st_mode
    except FileNotFoundError:
        return 0


def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate mapping key")
    return result


def load_yaml_batch(paths: list[Path]) -> dict[Path, bytes]:
    if not paths:
        return {}
    result = subprocess.run(["yq", "-o=json", "-I=0", "(fileIndex, .)", *paths], capture_output=True, check=False)
    if result.returncode:
        return {}
    # Keep the original JSON for per-file validation, including duplicate keys.
    lines = result.stdout.splitlines()
    documents: dict[Path, list[bytes]] = {path: [] for path in paths}
    for index, document in zip(lines[::2], lines[1::2], strict=True):
        documents[paths[int(index)]].append(document)
    return {path: b"\n".join(parts) or b"null" for path, parts in documents.items()}


def load_yaml(path: Path, document: bytes | None) -> dict[str, object]:
    if document is None:
        result = subprocess.run(["yq", "-o=json", "-I=0", ".", "-"], input=path.read_bytes(), capture_output=True, check=False)
        if result.returncode:
            raise RuntimeError(f"{path}: yq could not parse YAML")
        document = result.stdout
    try:
        return as_dict(cast("object", json.loads(document, object_pairs_hook=unique_keys)))
    except ValueError:
        raise ValueError(f"{path}: expected a single YAML document with unique mapping keys") from None


def matches_type(kind: str, value: object) -> bool:
    if kind == "integer":
        return type(value) is int or (type(value) is float and value.is_integer())
    return isinstance(value, JSON_TYPES[kind])


def check_exclusion(excluded: dict[str, object], value: dict[str, object], location: str, errors: list[str]) -> None:
    if excluded.keys() != {"required"}:
        raise ValueError("unsupported bundled schema exclusion")
    names = [str(name) for name in as_list(excluded["required"])]
    if all(name in value for name in names):
        subject = f"{location} ({value['id']})" if "id" in value else location
        errors.append(f"{subject}: cannot combine {' and '.join(names)}")


@final
class Specification:
    """Evaluate the keywords used by the pinned artifact schemas, with local references only."""

    def __init__(self) -> None:
        self.schemas = {
            name: as_dict(cast("object", json.loads((SCHEMAS / f"{name}.schema.json").read_text(encoding="utf-8"))))
            for name in (*ARTIFACTS.values(), "reference")
        }

    def check_reference(
        self, schema: dict[str, object], value: object, location: str, errors: list[str], references: list[tuple[str, str]]
    ) -> None:
        filename, fragment = str(schema["$ref"]).split("#/$defs/", 1)
        if filename != "reference.schema.json":
            raise ValueError("unsupported bundled schema reference")
        target = as_dict(as_dict(self.schemas["reference"]["$defs"])[fragment])
        if self.validate(target, value, location, errors, references) and fragment != "contract" and ":" not in cast("str", value):
            references.append((location, cast("str", value)))

    def validate_object(
        self, schema: dict[str, object], value: dict[str, object], location: str, errors: list[str], references: list[tuple[str, str]]
    ) -> None:
        properties = as_dict(schema.get("properties", {}))
        errors.extend(
            f"{location}: missing {key}" for key in sorted({str(item) for item in as_list(schema.get("required", ()))} - value.keys())
        )
        if schema.get("additionalProperties") is False and value.keys() - properties.keys():
            errors.append(f"{location}: contains unknown properties")
        if "not" in schema:
            check_exclusion(as_dict(schema["not"]), value, location, errors)
        for key, property_schema in properties.items():
            if key in value:
                _ = self.validate(as_dict(property_schema), value[key], f"{location}.{key}", errors, references)

    def validate_array(
        self, schema: dict[str, object], value: list[object], location: str, errors: list[str], references: list[tuple[str, str]]
    ) -> None:
        if len(value) < cast("int", schema.get("minItems", 0)):
            errors.append(f"{location}: requires at least {schema['minItems']} entries")
        if schema.get("uniqueItems") and len({json.dumps(item, sort_keys=True) for item in value}) != len(value):
            errors.append(f"{location}: entries must be unique")
        for index, item in enumerate(value):
            _ = self.validate(as_dict(schema["items"]), item, f"{location}[{index}]", errors, references)

    @staticmethod
    def validate_string(schema: dict[str, object], value: str, location: str, errors: list[str]) -> None:
        if len(value) < cast("int", schema.get("minLength", 0)):
            errors.append(f"{location}: must not be empty")
        if "pattern" in schema and not re.fullmatch(str(schema["pattern"]), value):
            errors.append(f"{location}: does not match {schema['pattern']}")

    def validate(
        self, schema: dict[str, object], value: object, location: str, errors: list[str], references: list[tuple[str, str]]
    ) -> bool:
        unsupported = schema.keys() - SCHEMA_KEYWORDS
        if unsupported:
            raise ValueError(f"unsupported bundled schema keywords: {', '.join(sorted(unsupported))}")
        if "$ref" in schema:
            self.check_reference(schema, value, location, errors, references)
        if "type" not in schema:
            return False
        kind = str(schema["type"])
        if not matches_type(kind, value):
            errors.append(f"{location}: expected {kind}")
            return False

        before = len(errors)
        if kind == "object":
            self.validate_object(schema, as_dict(value), location, errors, references)
        elif kind == "array":
            self.validate_array(schema, as_list(value), location, errors, references)
        elif kind == "string":
            self.validate_string(schema, cast("str", value), location, errors)
        if "minimum" in schema and cast("float", value) < cast("float", schema["minimum"]):
            errors.append(f"{location}: must be at least {schema['minimum']}")
        if "const" in schema and value != schema["const"]:
            errors.append(f"{location}: must equal {schema['const']!r}")
        return len(errors) == before


def artifact_paths(directory: Path, kind: str) -> Iterator[Path]:
    if kind != "contract-index":
        yield from sorted(path for path in directory.iterdir() if path.suffix == ".yaml")
        return
    for interface in sorted(directory.iterdir()):
        if stat.S_ISDIR(mode(interface)):
            index = interface / "api.yaml"
            if mode(index):
                yield index


def check_resource(directory: Path, name: str, suffix: str | None) -> bool:
    parts = Path(name).parts
    if (suffix is not None and Path(name).suffix != suffix) or any(
        not stat.S_ISDIR(mode(directory.joinpath(*parts[:i]))) for i in range(1, len(parts))
    ):
        return False
    resource = directory / name
    if not stat.S_ISREG(mode(resource)):
        return False
    if suffix == ".json":
        try:
            return isinstance(json.loads(resource.read_text(encoding="utf-8")), (dict, bool))
        except ValueError:
            return False
    return True


def check_contracts(path: Path, artifact: dict[str, object], errors: list[str]) -> list[dict[str, object]]:
    contracts = [as_dict(contract) for contract in as_list(artifact["contracts"])]
    for contract in contracts:
        for key, suffix in (("document", ".md"), ("schema", ".json")):
            if key in contract and not check_resource(path.parent, str(contract[key]), suffix):
                errors.append(f"{path}: {contract['id']}.{key} must name a local {suffix} file")
        errors.extend(
            f"{path}: {contract['id']}.resources must name a local file: {resource}"
            for resource in as_list(contract.get("resources", ()))
            if not check_resource(path.parent, str(resource), None)
        )
    return contracts


@dataclass
class Findings:
    errors: list[str] = field(default_factory=list)
    references: list[tuple[str, str]] = field(default_factory=list)
    identifiers: dict[str, Path] = field(default_factory=dict)


def check_forwards(path: Path, contracts: list[dict[str, object]], findings: Findings) -> None:
    for contract in contracts:
        if "forwards" not in contract:
            continue
        target = str(contract["forwards"])
        location = f"{path}: {contract['id']}.forwards"
        if target == contract["id"]:
            findings.errors.append(f"{location} must not name the contract itself")
        elif ":" not in target:
            findings.references.append((location, target))


def register_identifiers(path: Path, entries: list[dict[str, object]], identifiers: dict[str, Path], errors: list[str]) -> None:
    for entry in entries:
        identifier = str(entry["id"])
        if identifier in identifiers:
            errors.append(f"{path}: duplicate ID {identifier} (also in {identifiers[identifier]})")
        _ = identifiers.setdefault(identifier, path)


def readable_entries(artifact: dict[str, object], kind: str) -> list[dict[str, object]]:
    candidates = [artifact]
    contracts = artifact.get("contracts")
    if kind == "contract-index" and isinstance(contracts, list):
        candidates.extend(cast("dict[str, object]", contract) for contract in cast("list[object]", contracts) if isinstance(contract, dict))
    return [candidate for candidate in candidates if isinstance(candidate.get("id"), str)]


def check_artifact(path: Path, kind: str, artifact: dict[str, object], specification: Specification, findings: Findings) -> None:
    errors, references, identifiers = findings.errors, findings.references, findings.identifiers
    if not specification.validate(specification.schemas[kind], artifact, str(path), errors, references):
        register_identifiers(path, readable_entries(artifact, kind), identifiers, errors)
        return
    entries = [artifact]
    if kind == "contract-index":
        contracts = check_contracts(path, artifact, errors)
        check_forwards(path, contracts, findings)
        entries.extend(contracts)
    elif path.stem != artifact["id"]:
        errors.append(f"{path}: ID {artifact['id']} does not match the file name")
    register_identifiers(path, entries, identifiers, errors)


def check() -> tuple[list[str], int]:
    root = Path("why")
    if not mode(root):
        return [], 0
    if not stat.S_ISDIR(mode(root)):
        return ["why: expected a local directory"], 0

    specification = Specification()
    findings = Findings()
    artifacts: dict[Path, str] = {}
    for folder, kind in ARTIFACTS.items():
        directory = root / folder
        if not mode(directory):
            continue
        if not stat.S_ISDIR(mode(directory)):
            findings.errors.append(f"{directory}: expected a local directory")
            continue
        for path in artifact_paths(directory, kind):
            if stat.S_ISREG(mode(path)):
                artifacts[path] = kind
            else:
                findings.errors.append(f"{path}: expected a local YAML file")
    documents = load_yaml_batch(list(artifacts))
    for path, kind in artifacts.items():
        check_artifact(path, kind, load_yaml(path, documents.get(path)), specification, findings)
    findings.errors.extend(
        f"{location}: unknown local reference {reference}"
        for location, reference in findings.references
        if reference not in findings.identifiers
    )
    return findings.errors, len(findings.identifiers)


def main() -> int:
    try:
        errors, count = check()
    except FileNotFoundError as error:
        print(f"ERROR: missing file or tool: {cast('str | None', error.filename)}", file=sys.stderr)
        return 2
    except (OSError, RuntimeError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    except Exception as error:  # Technical errors must return 2.
        print(f"ERROR: unexpected {type(error).__name__}", file=sys.stderr)
        raise SystemExit(2) from error
    if errors:
        for error in errors:
            print(f"FAIL: {error}", file=sys.stderr)
        return 1
    print(f"PASS: validated {count} Why artifact IDs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
