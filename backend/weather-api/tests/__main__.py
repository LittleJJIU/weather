"""Layered unittest entry point; expected failures remain ordinary failures."""
import argparse
import json
import subprocess
import sys
import unittest
from pathlib import Path


SUITES = ("unit", "integration", "regression")


def _normalized_test_id(test):
    # unittest appends a human-readable subTest parameter suffix to failure IDs.
    return test.id().split(" (", 1)[0]


def _baseline_result(suite, verbose=False):
    expected = set(json.loads((Path(__file__).parent / "known_failures.json").read_text())["failures"])
    tests = unittest.defaultTestLoader.discover(
        f"tests/{suite}", pattern="test*.py", top_level_dir=".")
    result = unittest.TextTestRunner(verbosity=2 if verbose else 1).run(tests)
    observed = {_normalized_test_id(test) for test, _ in result.failures + result.errors}
    missing, unexpected = expected - observed, observed - expected
    if missing:
        print("Recorded failures unexpectedly absent: " + ", ".join(sorted(missing)), file=sys.stderr)
    if unexpected:
        print("New failures: " + ", ".join(sorted(unexpected)), file=sys.stderr)
    return int(bool(missing or unexpected))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m tests")
    parser.add_argument("--suite", choices=(*SUITES, "all"), default="all")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument(
        "--enforce-known-failures", action="store_true",
        help="integration only: pass iff observed failures exactly match the reviewed manifest")
    args = parser.parse_args(argv)
    if args.enforce_known_failures:
        if args.suite != "integration":
            parser.error("--enforce-known-failures requires --suite integration")
        return _baseline_result(args.suite, args.verbose)
    suites = SUITES if args.suite == "all" else (args.suite,)
    failed = False
    for suite in suites:
        command = [sys.executable, "-m", "unittest", "discover", "-s", f"tests/{suite}",
                   "-t", ".", "-p", "test*.py", "-v" if args.verbose else "-q"]
        result = subprocess.run(command, check=False)
        failed = failed or result.returncode != 0
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
