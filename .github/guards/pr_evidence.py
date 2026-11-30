#!/usr/bin/env python3
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from pr_issue import DEPENDABOT

CORPUS_ROOT = "requirements/"
OPENS = "## Evidence"
GATE_STEPS = "### Gate steps"
GATE_COMMIT = re.compile(r"Gate results of commit `([^`]*)`\.")
# @req> GUARD-88726011@me5bzLGdPzER xosrzr
PRINTED = re.compile(r"#{2,3} .+"
                     r"|No item was touched\."
                     r"|Tracked files have uncommitted changes\."
                     r"|- \S+"
                     r"|  - `[^`]+` in `[^`]+`: .+"
                     r"|  - whole file `[^`]+`: .+"
                     r"|- `reqctl \w+`: .+")
REMEDY = ("run `reqctl evidence` on {head} and put what it prints in the pull "
          "request body, then save the body; the check runs again on the edit")


# @req> GUARD-88726011@me5bzLGdPzER i2kreu
def git(*argv):
    return subprocess.run(["git", *argv], capture_output=True, text=True, check=False)


def changed(base, head):
    done = git("diff", "--name-only", "--no-renames", f"origin/{base}...{head}")
    if done.returncode:
        raise SystemExit(f"::error::cannot list what {head} changes against "
                         f"origin/{base}: {done.stderr.strip()}")
    return done.stdout.splitlines()


def printed(base, head):
    with tempfile.TemporaryDirectory() as scratch:
        tree = Path(scratch, "head")
        added = git("worktree", "add", "--detach", str(tree), head)
        if added.returncode:
            raise SystemExit(f"::error::cannot check out {head}: {added.stderr.strip()}")
        try:
            done = subprocess.run(["reqctl", "evidence", "--base", f"origin/{base}"],
                                  cwd=tree, capture_output=True, text=True, check=False)
        finally:
            git("worktree", "remove", "--force", str(tree))
    if done.returncode:
        raise SystemExit(f"::error::reqctl evidence cannot print the evidence block "
                         f"of {head}: {done.stderr.strip()}")
    return done.stdout.splitlines()


def through_gate_steps(lines):
    for at, line in enumerate(lines):
        if line == GATE_STEPS:
            return lines[:at + 1]
    return None


def compared(lines):
    return [line for line in lines if PRINTED.fullmatch(line)]


# @req> GUARD-96921479@-ads2sdGLTQp 4f7hed
def gated(lines):
    commits = []
    for line in lines:
        if line.startswith("#"):
            break
        found = GATE_COMMIT.fullmatch(line)
        if found:
            commits.append(found.group(1))
    return commits


# @req> GUARD-88726011@me5bzLGdPzER llfhrt
# @req> GUARD-96921479@-ads2sdGLTQp wmbmdy
def blocks(body):
    lines = [line.rstrip() for line in (body or "").splitlines()]
    for at, line in enumerate(lines):
        if line == OPENS:
            block = through_gate_steps(lines[at:])
            if block is not None:
                yield compared(block), gated(lines[at + len(block):])


# @req> GUARD-88726011@me5bzLGdPzER w74zaf
def mismatched(held, want, head):
    lacks = [line for line in want if line not in held]
    extra = [line for line in held if line not in want]
    return (f"the evidence block in the body is not the one reqctl prints for the "
            f"head commit {head}"
            + "".join(f"; it lacks {line!r}" for line in lacks)
            + "".join(f"; it holds {line!r}, which reqctl does not print"
                      for line in extra)
            + ("; it holds them out of order" if not lacks and not extra else "")
            + " -- " + REMEDY.format(head=head))


# @req> GUARD-88726011@me5bzLGdPzER iiunrh
def faults(body, want, head):
    found = list(blocks(body))
    if not found:
        return ["the body holds no evidence block -- " + REMEDY.format(head=head)]
    held, commits = next((block for block in found if block[0] == want), found[0])
    # @req> GUARD-96921479@-ads2sdGLTQp kerrbg
    return ([] if held == want else [mismatched(held, want, head)]) + [
        f"the evidence block in the body states gate steps of commit {commit}, "
        f"not of the head commit {head} -- run python .github/verify.py on "
        f"{head}, then " + REMEDY.format(head=head)
        for commit in commits if commit != head]


# @req> GUARD-88726011@me5bzLGdPzER nqi7yr
def main():
    try:
        pull = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())["pull_request"]
        head, base = os.environ["HEAD_SHA"], os.environ["BASE_REF"]
    except (KeyError, TypeError, OSError, ValueError) as broken:
        print(f"::error::cannot read the pull request event: {broken!r}")
        return 1
    # @req> GUARD-96921479@-ads2sdGLTQp 7qczfb
    if (pull.get("user") or {}).get("login") == DEPENDABOT:
        print("dependabot opened this pull request, so its body need not hold the "
              "evidence block")
        return 0
    if all(path.startswith(CORPUS_ROOT) for path in changed(base, head)):
        print(f"this pull request changes no file outside {CORPUS_ROOT}, so its "
              "body need not hold the evidence block")
        return 0
    want = through_gate_steps(printed(base, head))
    if want is None:
        print(f"::error::reqctl evidence printed no {GATE_STEPS!r} heading for {head} "
              "-- make .github/guards/pr_evidence.py read the block reqctl evidence "
              "now prints")
        return 1
    found = faults(pull.get("body"), compared(want), head)
    for fault in found:
        print(f"::error::{fault}")
    if not found:
        print(f"the body holds the evidence block reqctl prints for {head}")
    return 1 if found else 0


# @req> GUARD-88726011@me5bzLGdPzER ygh35y
if __name__ == "__main__":
    sys.exit(main())
