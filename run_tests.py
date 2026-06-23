"""Run the offline test suites. No network, no LLM, deterministic.

    python run_tests.py
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# Mark the process tree as a test run so the best-effort archive writer suppresses
# writes to the real default log during the battery (explicit temp paths still write).
TEST_ENV = {**os.environ, "REVIEWER_TESTING": "1"}

SUITES = [
    "tests/test_secret_scan.py",
    "tests/test_review_prefs.py",
    "tests/test_review_variants.py",
]


def main():
    failures = 0
    for suite in SUITES:
        print(f"\n{'=' * 60}\n  {suite}\n{'=' * 60}")
        result = subprocess.run([sys.executable, suite], cwd=str(ROOT), env=TEST_ENV)
        if result.returncode != 0:
            failures += 1
    print(f"\n{'=' * 60}")
    print(f"  SUITES: {len(SUITES) - failures}/{len(SUITES)} passed")
    print(f"{'=' * 60}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
