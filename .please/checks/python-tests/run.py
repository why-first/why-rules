"""Run the tests of every Rule, each in its own interpreter."""

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def run_test(test: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", str(test)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", check=False
    )


def main() -> int:
    tests = sorted(Path("rules").rglob("test_*.py"))
    failed = False
    with ThreadPoolExecutor() as executor:
        for test, result in zip(tests, executor.map(run_test, tests), strict=True):
            if result.stdout:
                print(result.stdout, end="" if result.stdout.endswith("\n") else "\n", file=sys.stderr)
            if result.returncode != 0:
                print(f"FAIL: {test}", file=sys.stderr)
                failed = True
    return int(failed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:  # A crash is a technical failure, never a FAIL verdict.
        print(f"ERROR: {type(error).__name__}: {error}", file=sys.stderr)
        raise SystemExit(2) from error
