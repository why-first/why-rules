"""Offline tests for the Why upkeep rule."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import final, override

CHECK = Path(__file__).resolve().with_name("check.py")
INDEX: dict[str, object] = {"id": "API-0001", "contracts": [{"id": "CON-0001", "document": "interface.md"}]}
DOCUMENT = "why/contracts/example/interface.md"


@final
class WhyUpkeepTest(unittest.TestCase):
    root = Path()
    output = ""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def write(self, name: str, value: str | dict[str, object]) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")

    def requirement(self, number: int = 1, **fields: object) -> None:
        identifier = f"REQ-{number:04d}"
        self.write(f"why/requirements/{identifier}.yaml", {"id": identifier, "description": "A condition.", **fields})

    def decision(self, number: int, **fields: object) -> None:
        identifier = f"DEC-{number:04d}"
        self.write(f"why/decisions/{identifier}.yaml", {"id": identifier, **fields})

    def document(self, text: str) -> None:
        self.write("why/contracts/example/api.yaml", INDEX)
        self.write(DOCUMENT, text)

    def verdict(self, expected: int, *messages: str, env: dict[str, str] | None = None) -> None:
        result = subprocess.run([sys.executable, "-B", str(CHECK)], cwd=self.root, capture_output=True, text=True, env=env, check=False)
        output = self.output = result.stdout + result.stderr
        self.assertEqual(result.returncode, expected, output)
        self.assertTrue(output.startswith(("PASS:", "FAIL:", "ERROR:")[expected]), output)
        for message in messages:
            self.assertIn(message, output)

    def test_repository_without_why_passes(self) -> None:
        self.verdict(0)

    def test_citations_of_a_replaced_decision_fail(self) -> None:
        self.decision(1)
        self.decision(2, supersedes=["DEC-0001"])
        self.requirement(1, decisions=["DEC-0001"])
        self.requirement(2, description="As DEC-0001 says.")
        self.write("why/components/COMP-0001.yaml", {"id": "COMP-0001", "purpose": "See DEC-0001."})
        self.document("See [the decision](../../decisions/DEC-0001.yaml).\n")
        self.verdict(1, f"{DOCUMENT}: cites DEC-0001, which is replaced by DEC-0002")
        self.assertEqual(self.output.count("cites DEC-0001"), 4, self.output)

    def test_history_and_other_repositories_may_cite_a_decision(self) -> None:
        self.decision(1)
        self.decision(2, supersedes=["DEC-0001"], context="DEC-0001 was chosen first.")
        self.decision(3, supersedes=["shared:DEC-0002"])
        self.requirement(1, obsolete=True, decisions=["DEC-0001"])
        self.requirement(2, decisions=["DEC-0002", "shared:DEC-0001"])
        self.document("https://github.com/example-org/other/blob/main/why/decisions/DEC-0001.yaml\n")
        self.verdict(0)

    def exceptions(self, *lines: str) -> None:
        self.write(".please/why-size-exceptions.txt", "".join(f"{line}\n" for line in lines))

    def component(self, words: int) -> None:
        fields: dict[str, object] = {
            "purpose": "word " * (words - 3),
            "scope": ["word"],
            "out_of_scope": [{"description": "word"}],
            "must_not": ["word"],
        }
        self.write("why/components/COMP-0001.yaml", fields)

    def test_each_kind_passes_at_its_limit_and_fails_above_it(self) -> None:
        self.requirement(description="word\n " * 300, rationale="word " * 900)
        self.decision(1, context="word " * 200, decision="word " * 200, rationale="word " * 200)
        self.component(300)
        self.verdict(0)
        self.requirement(description="word " * 301)
        self.decision(1, context="word " * 201, decision="word " * 200, rationale="word " * 200)
        self.component(301)
        self.verdict(
            1,
            "REQ-0001.yaml: REQ-0001 has 301 words, the limit is 300. Do not rephrase",
            "DEC-0001.yaml: DEC-0001 has 601 words, the limit is 600",
            "COMP-0001.yaml: COMP-0001 has 301 words, the limit is 300",
            "maintainer's consent",
        )

    def test_contracts_obsolete_requirements_and_replaced_decisions_have_no_limit(self) -> None:
        self.document("word " * 5000)
        self.requirement(description="word " * 301, obsolete=True)
        self.decision(1, context="word " * 601)
        self.decision(2, supersedes=["DEC-0001"])
        self.verdict(0)

    def test_listed_artifact_may_grow_to_its_own_limit(self) -> None:
        self.exceptions("# Agreed by the maintainer.", "", "REQ-0001 400 One table of states.")
        for words in (301, 400):
            self.requirement(description="word " * words)
            self.verdict(0)
        self.requirement(description="word " * 401)
        self.verdict(1, "REQ-0001 has 401 words, its exception allows 400. Do not rephrase")

    def test_stale_entries_fail(self) -> None:
        self.requirement(1)
        self.requirement(2, description="word " * 301, obsolete=True)
        self.decision(1, context="word " * 601)
        self.decision(2, supersedes=["DEC-0001"])
        self.exceptions("REQ-0001 400 R.", "REQ-0002 400 R.", "DEC-0001 700 R.", "REQ-0009 400 R.", "CON-0001 400 R.")
        self.verdict(
            1,
            "REQ-0001 is within 300 words",
            "REQ-0002 is obsolete",
            "DEC-0001 is replaced",
            "REQ-0009 is not a requirement",
            "CON-0001 is not a requirement",
        )

    def test_malformed_and_duplicate_entries_fail(self) -> None:
        self.requirement(description="word " * 301)
        self.exceptions("REQ-0001 400 R.", "REQ-0001 500 R.", "REQ-0002 350 R.", "REQ-0003 400")
        self.verdict(
            1,
            "why-size-exceptions.txt:2: REQ-0001 is listed twice",
            "why-size-exceptions.txt:3: expected an ID, a limit in full hundreds and a reason",
            "why-size-exceptions.txt:4: expected",
        )

    def test_issue_references_fail_in_every_artifact(self) -> None:
        references = ("#12", "example-org/other#3", "https://github.com/example-org/other/issues/4")
        self.requirement(description=f"See {references[0]}.")
        self.decision(1, context=f"Raised in ({references[1]}).")
        self.write("why/components/COMP-0001.yaml", {"purpose": "[#7](https://github.com/example-org/other/pull/7)"})
        self.write("why/contracts/example/api.yaml", {**INDEX, "name": "API #8"})
        self.write(DOCUMENT, f"Follow {references[2]}\n")
        self.verdict(
            1,
            f"REQ-0001.yaml: refers to the issue or pull request {references[0]}",
            f"DEC-0001.yaml: refers to the issue or pull request {references[1]}",
            "COMP-0001.yaml: refers to the issue or pull request https://github.com/example-org/other/pull/7",
            "api.yaml: refers to the issue or pull request #8",
            f"interface.md: refers to the issue or pull request {references[2]}",
        )

    def test_code_fragments_colors_and_obsolete_requirements_are_not_references(self) -> None:
        self.requirement(1, obsolete=True, description="Done in #12.")
        self.requirement(2, description="Printed as `#12` in the color #251257 or #1a2b3c.")
        self.document("""```text
#12
```

~~~~
```
example-org/other#3
~~~~

Inline ``a ` #4`` and [a section](#2) of [the guide](docs/guide.md#3), https://example.org/page#5.

# Heading

&#123;
""")
        self.verdict(0)

    def test_every_violation_is_reported_at_once(self) -> None:
        self.decision(1)
        self.decision(2, supersedes=["DEC-0001"])
        self.requirement(decisions=["DEC-0001"], description="#12 " * 301)
        self.verdict(1, "cites DEC-0001", "refers to the issue", "has 301 words")

    def test_unreadable_yaml_is_an_error(self) -> None:
        self.write("why/requirements/REQ-0001.yaml", "id: [\n")
        self.verdict(2, "REQ-0001.yaml")

    def test_missing_tool_is_an_error(self) -> None:
        self.requirement()
        self.verdict(2, "yq", env={**os.environ, "PATH": ""})


if __name__ == "__main__":
    _ = unittest.main()
