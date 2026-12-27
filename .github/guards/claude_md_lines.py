#!/usr/bin/env python3
import sys

from citations import count
from references import read

FILE = "CLAUDE.md"
LIMIT = "claude_md_line_limit"


# @req> GUARD-63655971@EfPTsdD4-2DX gple25
def main():
    held, most = len(read(FILE).encode().splitlines()), count(LIMIT)
    if held > most:
        print(f"::error file={FILE}::{FILE} holds {held} lines, over the {most} that "
              f"{LIMIT} states -- tighten its wording")
        return 1
    print(f"{FILE} holds {held} of at most {most} lines")
    return 0


# @req> GUARD-63655971@EfPTsdD4-2DX 7eek57
if __name__ == "__main__":
    sys.exit(main())
