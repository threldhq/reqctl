#!/usr/bin/env python3
import argparse
import json
import os
import subprocess
import sys

from reqctl import graph


def read(*argv):
    # @req+ GUARD-87780053@FAmfCmKiJnLk t2bzx7
    try:
        found = subprocess.run(["reqctl", "--json", *argv],
                               capture_output=True, text=True, check=False)
    except FileNotFoundError as missing:
        raise SystemExit(f"cannot run reqctl: {missing}")
    try:
        return json.loads(found.stdout)
    except json.JSONDecodeError:
        said = (found.stderr.strip() or found.stdout.strip()
                or f"reqctl exited {found.returncode} printing nothing")
        raise SystemExit(f"cannot read {argv[0]}: {said}")
    # @req- t2bzx7


def count(parameter):
    try:
        return int(read("context", parameter)[0]["value"][0])
    except (LookupError, TypeError, ValueError):
        raise SystemExit(f"::error::{parameter} holds no count") from None


def faults(data, base):
    if "problems" not in data or "stale" not in data:
        raise SystemExit(
            f"cannot read trace: {data.get('error', 'malformed trace output')}")
    rows = [graph.outdated(row) for row in (
        data["stale"] if base else graph.identified(data["stale"], data["citations"]))]
    # @req> REQ-88079673@EiXeHoq_wF_z mle2ez
    if not base:
        return data["problems"] + rows, []
    return data["problems"], rows


# @req> GUARD-12397751@ZZpZOVKQVB3u csp7db
def main():
    # @req+ GUARD-12397751@ZZpZOVKQVB3u 7skmd6
    # @req+ REQ-57367860@Ru8k-xWkVYxO xo2wve
    # @req+ REQ-53246456@QyWuIwzUUElO uuksxj
    base = os.environ.get("BASE_REF", "")
    found, behind = faults(read("trace", *(["--base", f"origin/{base}"] if base else [])), base)
    # @req- uuksxj
    # @req- xo2wve
    # @req> REQ-53246456@QyWuIwzUUElO howxzn
    for row in behind:
        print("::notice::behind the corpus, here or in the pull request that "
              f"carries the code: {row}")
    for fault in found:
        print(f"::error::{fault}")
    return 1 if found else 0
    # @req- 7skmd6


# @req> GUARD-12397751@ZZpZOVKQVB3u yee4sd
if __name__ == "__main__":
    argparse.ArgumentParser().parse_args()
    sys.exit(main())
