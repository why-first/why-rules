"""Check the repository file and documentation links in the consumer working tree."""

import json
import os
import posixpath
import re
import stat
import subprocess
import sys
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import cache
from html.parser import HTMLParser
from pathlib import Path
from typing import cast, final, override
from urllib.parse import SplitResult, unquote, urlsplit

SCHEMAS = Path(__file__).resolve().parent / "schemas"
DECLARATION = Path("why/repository.yaml")
MARKDOWN = {".md", ".markdown"}
ARTIFACT = re.compile(r"why/(?:(?:requirements|decisions|components)/[^/]+\.yaml|contracts/[^/]+/api\.yaml)")
JSON_TYPES: dict[str, type] = {"object": dict, "array": list, "string": str, "integer": int}
LINK_ATTRIBUTES = {"a": "href", "img": "src"}
MIN_PATH_PARTS = 3
PANDOC_THREADS = 8

type Schema = dict[str, object]


class InvalidDeclarationError(ValueError):
    pass


def as_dict(value: object) -> dict[str, object]:
    return cast("dict[str, object]", value)


def as_list(value: object) -> list[object]:
    return cast("list[object]", value)


def load_schema(name: str) -> Schema:
    return as_dict(cast("object", json.loads((SCHEMAS / f"{name}.schema.json").read_text(encoding="utf-8"))))


def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate YAML key")
    return result


def load_yaml(path: Path, *, declaration: bool = False) -> object:
    result = subprocess.run(["yq", "-o=json", "-I=0", ".", "-"], input=path.read_bytes(), capture_output=True, check=False)
    if result.returncode:
        if declaration and result.returncode == 1 and b"bad file '-':" in result.stderr:
            raise InvalidDeclarationError("invalid YAML")
        raise RuntimeError(f"{path}: yq could not parse YAML")
    try:
        return cast("object", json.loads(result.stdout, object_pairs_hook=unique_keys))
    except ValueError:
        if declaration:
            raise InvalidDeclarationError("expected one YAML document with unique keys") from None
        raise RuntimeError(f"{path}: expected one YAML document with unique keys") from None


def load_yaml_batch(paths: list[Path]) -> dict[Path, object]:
    """Read the files with one yq call; files that are not exactly one valid document are left for load_yaml."""
    if not paths:
        return {}
    result = subprocess.run(
        ["yq", "-o=json", "-I=0", "(filename, .)", *(path.as_posix() for path in paths)], capture_output=True, check=False
    )
    if result.returncode:
        return {}
    lines = result.stdout.decode("utf-8").splitlines()
    documents: dict[str, list[object]] = {}
    try:
        for name, document in zip(lines[::2], lines[1::2], strict=True):
            found = cast("object", json.loads(document, object_pairs_hook=unique_keys))
            documents.setdefault(cast("str", json.loads(name)), []).append(found)
    except ValueError:
        return {}
    return {path: found[0] for path in paths if len(found := documents.get(path.as_posix(), [])) == 1}


def validate_object(schema: Schema, value: dict[str, object], location: str, definitions: Schema) -> None:
    properties = as_dict(schema["properties"])
    if set(as_list(schema["required"])) - value.keys():
        raise InvalidDeclarationError(f"{location}: missing required properties")
    if schema.get("additionalProperties") is False and value.keys() - properties.keys():
        raise InvalidDeclarationError(f"{location}: contains unknown properties")
    for key, item in value.items():
        validate(as_dict(properties[key]), item, f"{location}.{key}", definitions)


def validate_array(schema: Schema, value: list[object], location: str, definitions: Schema) -> None:
    if len(value) < cast("int", schema.get("minItems", 0)):
        raise InvalidDeclarationError(f"{location}: requires at least {schema['minItems']} entries")
    if schema.get("uniqueItems") and len({json.dumps(item, sort_keys=True) for item in value}) != len(value):
        raise InvalidDeclarationError(f"{location}: entries must be unique")
    for index, item in enumerate(value):
        validate(as_dict(schema["items"]), item, f"{location}[{index}]", definitions)


def validate(schema: Schema, value: object, location: str, definitions: Schema) -> None:
    """Validate the object, array, integer and pattern constraints of the pinned repository file schema."""
    if "$ref" in schema:
        validate(as_dict(definitions[str(schema["$ref"]).removeprefix("#/$defs/")]), value, location, definitions)
        return
    kind = str(schema["type"])
    if not isinstance(value, JSON_TYPES[kind]) or isinstance(value, bool):
        raise InvalidDeclarationError(f"{location}: expected {kind}")
    if kind == "object":
        validate_object(schema, as_dict(value), location, definitions)
    elif kind == "array":
        validate_array(schema, as_list(value), location, definitions)
    elif kind == "integer":
        if cast("int", value) < cast("int", schema["minimum"]):
            raise InvalidDeclarationError(f"{location}: must be at least {schema['minimum']}")
    elif not re.fullmatch(str(schema["pattern"]), cast("str", value)):
        raise InvalidDeclarationError(f"{location}: invalid format")


def normalized_source(source: object) -> str:
    return str(source).removeprefix("github:").lower()


def read_declaration(loaded: dict[Path, object]) -> tuple[str, dict[str, str]]:
    schema = load_schema("repository")
    declaration = as_dict(loaded[DECLARATION] if DECLARATION in loaded else load_yaml(DECLARATION, declaration=True))
    validate(schema, declaration, str(DECLARATION), as_dict(schema["$defs"]))
    own = as_dict(declaration["repository"])
    linked: dict[str, str] = {}
    for item in as_list(declaration["linked"]):
        entry = as_dict(item)
        alias = str(entry["alias"])
        if alias == own["alias"] or alias in linked:
            raise InvalidDeclarationError(f"{DECLARATION}: duplicate alias {alias}")
        linked[alias] = normalized_source(entry["source"])
    return normalized_source(own["source"]), linked


@final
class Document(HTMLParser):
    def __init__(self, html: str) -> None:
        super().__init__()
        self.anchors: set[str] = set()
        self.links: list[str] = []
        self.text: list[str] = []
        self.in_pre = False
        self.feed(html)
        self.close()

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "pre":
            self.in_pre = True
        if self.in_pre:
            return
        attributes = dict(attrs)
        identifier = attributes.get("id")
        if identifier:
            self.anchors.add(identifier)
        name = attributes.get("name")
        if tag == "a" and name:
            self.anchors.add(name)
        link_attribute = LINK_ATTRIBUTES.get(tag)
        link = attributes.get(link_attribute) if link_attribute else None
        if link:
            self.links.append(link)

    @override
    def handle_endtag(self, tag: str) -> None:
        if tag == "pre":
            self.in_pre = False

    @override
    def handle_data(self, data: str) -> None:
        if not self.in_pre:
            self.text.append(data)


def markdown(path: Path) -> Document:
    result = subprocess.run(
        ["pandoc", "--sandbox", "--from=gfm", "--to=html", "--syntax-highlighting=none", "--wrap=none"],
        input=path.read_bytes(),
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(f"{path}: pandoc could not parse Markdown")
    return Document(result.stdout.decode("utf-8"))


def markdown_documents(paths: list[Path]) -> dict[Path, Document]:
    with ThreadPoolExecutor(max_workers=PANDOC_THREADS) as pool:
        return dict(zip(paths, pool.map(markdown, paths), strict=True))


def snapshot() -> set[Path]:
    listing = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], capture_output=True, check=False)
    if listing.returncode:
        raise RuntimeError("git could not list the repository files")
    root = Path.cwd()
    paths = {Path(os.fsdecode(name)) for name in listing.stdout.split(b"\0") if name}

    @cache
    def inside(directory: Path) -> bool:
        return directory.resolve().is_relative_to(root)

    def regular(path: Path) -> bool:
        try:
            return not stat.S_ISLNK(path.lstat().st_mode) and inside(path.parent)
        except OSError:
            return False

    return {path for path in paths if regular(path)}


def strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, JSON_TYPES["object"]):
        for item in as_dict(value).values():
            yield from strings(item)
    elif isinstance(value, JSON_TYPES["array"]):
        for item in as_list(value):
            yield from strings(item)


def artifact_texts(path: Path, document: object) -> Iterator[tuple[str, Iterable[str]]]:
    """Yield the strings of an artifact; a forwarded contract is reported with the contract that names it."""
    contracts = as_dict(document).get("contracts") if isinstance(document, JSON_TYPES["object"]) else None
    if isinstance(contracts, JSON_TYPES["array"]):
        remaining: list[object] = []
        for contract in as_list(contracts):
            entry = dict(as_dict(contract)) if isinstance(contract, JSON_TYPES["object"]) else {}
            target = entry.pop("forwards", None)
            if isinstance(target, str):
                yield f"{path}: {entry.get('id')}.forwards", [target]
            remaining.append(entry or contract)
        document = {**as_dict(document), "contracts": remaining}
    yield str(path), strings(document)


def repository(url: SplitResult) -> str | None:
    if url.scheme not in {"", "http", "https"} or url.hostname not in {"github.com", "www.github.com"}:
        return None
    parts = unquote(url.path).lower().split("/")
    if len(parts) >= MIN_PATH_PARTS and parts[1] and parts[2]:
        return f"{parts[1]}/{parts[2].removesuffix('.git')}"
    return None


def local_target(source: Path, url: SplitResult) -> Path:
    path = unquote(url.path)
    if not path:
        return source
    if path.startswith("/"):
        return Path(posixpath.normpath(path.lstrip("/")))
    return Path(posixpath.normpath(source.parent / path))


@dataclass
class LinkChecker:
    documents: dict[Path, Document]
    locations: set[Path]
    own: str | None
    linked: dict[str, str]
    errors: list[str] = field(default_factory=list)
    used: set[str] = field(default_factory=set)
    html: dict[Path, Document] = field(default_factory=dict)

    def check_all(self) -> None:
        for source, document in self.documents.items():
            for link in document.links:
                self.check_link(source, link)

    def check_link(self, source: Path, link: str) -> None:
        try:
            url = urlsplit(link)
            repo = repository(url)
        except ValueError:
            self.errors.append(f"{source}: malformed link {link!r}")
            return
        if url.scheme or url.netloc:
            self.check_external(source, repo)
            return
        target = local_target(source, url)
        if target not in self.locations or (url.path.endswith("/") and not target.is_dir()):
            self.errors.append(f"{source}: missing local target {link!r}")
        elif url.fragment:
            self.check_anchor(source, link, target, url)

    def check_external(self, source: Path, repo: str | None) -> None:
        if repo:
            self.used.add(repo)
        if (
            self.own
            and repo
            and repo.partition("/")[0] == self.own.partition("/")[0]
            and repo != self.own
            and repo not in self.linked.values()
        ):
            self.errors.append(f"{source}: undeclared GitHub repository {repo}")

    def check_anchor(self, source: Path, link: str, target: Path, url: SplitResult) -> None:
        if target.suffix.lower() in {".html", ".htm"} and target.is_file() and target not in self.html:
            self.html[target] = Document(target.read_text(encoding="utf-8"))
        anchored = self.documents.get(target) or self.html.get(target)
        if not anchored or unquote(url.fragment) not in anchored.anchors:
            self.errors.append(f"{source}: missing anchor {link!r}")


def check_links(documents: dict[Path, Document], paths: set[Path], own: str | None, linked: dict[str, str]) -> tuple[list[str], set[str]]:
    locations = paths | {parent for path in paths for parent in path.parents}
    checker = LinkChecker(documents, locations, own, linked)
    checker.check_all()
    return checker.errors, checker.used


def check_aliases(texts: dict[str, Iterable[str]], linked: dict[str, str]) -> tuple[list[str], set[str]]:
    pattern = str(load_schema("reference")["pattern"])
    reference = re.compile(rf"(?<![\w:/-])(?:{pattern[1:-1]})(?![\w-])")
    errors: list[str] = []
    used_aliases: set[str] = set()
    for location, parts in texts.items():
        for part in parts:
            for match in reference.finditer(part):
                text = part[match.start() : match.end()]
                alias, separator, _ = text.partition(":")
                if not separator:
                    continue
                if alias not in linked:
                    errors.append(f"{location}: undeclared Why alias {alias} in {text}")
                used_aliases.add(alias)
    return errors, used_aliases


def check() -> tuple[list[str], int]:
    paths = snapshot()
    artifacts = [path for path in sorted(paths) if ARTIFACT.fullmatch(path.as_posix()) and path.is_file()]
    loaded = load_yaml_batch([DECLARATION, *artifacts] if DECLARATION in paths else artifacts)
    own, linked = None, {}
    if DECLARATION in paths:
        try:
            own, linked = read_declaration(loaded)
        except InvalidDeclarationError as error:
            return [str(error)], 0
    elif DECLARATION.is_symlink():
        return [f"{DECLARATION}: expected a local YAML file"], 0

    documents = markdown_documents([path for path in sorted(paths) if path.suffix.lower() in MARKDOWN and path.is_file()])
    errors, used_sources = check_links(documents, paths, own, linked)
    texts: dict[str, Iterable[str]] = {str(path): document.text for path, document in documents.items()}
    for path in artifacts:
        texts.update(artifact_texts(path, loaded[path] if path in loaded else load_yaml(path)))

    alias_errors, used_aliases = check_aliases(texts, linked)
    errors.extend(alias_errors)
    errors.extend(
        f"{DECLARATION}: unused linked repository {alias} ({source})"
        for alias, source in linked.items()
        if alias not in used_aliases and source not in used_sources
    )
    return errors, len(documents)


def main() -> int:
    try:
        errors, count = check()
    except FileNotFoundError as error:
        print(f"ERROR: missing file or tool: {cast('str | None', error.filename)}", file=sys.stderr)
        return 2
    except RuntimeError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    except Exception as error:  # Technical errors must return 2.
        print(f"ERROR: unexpected {type(error).__name__}", file=sys.stderr)
        raise SystemExit(2) from error
    if errors:
        for error in errors:
            print(f"FAIL: {error}", file=sys.stderr)
        return 1
    print(f"PASS: validated Why links in {count} Markdown files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
