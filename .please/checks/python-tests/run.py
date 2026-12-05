"""Run the tests of every Rule, each in its own interpreter."""

import subprocess
import sys
from pathlib import Path


def main() -> int:
    tests = sorted(Path("rules").rglob("test_*.py"))
    failed = [str(test) for test in tests if subprocess.run([sys.executable, "-B", str(test)], check=False).returncode != 0]
    for test in failed:
        print(f"FAIL: {test}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:  # A crash is a technical failure, never a FAIL verdict.
        print(f"ERROR: {type(error).__name__}: {error}", file=sys.stderr)
        raise SystemExit(2) from error
