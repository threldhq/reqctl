#!/usr/bin/env python3
import os
import sys

from citations import count
from pr_issue import DEPENDABOT

LIMIT = "pull_request_body_limit"


# @req> GUARD-75307326@87Uz0X-YLSgW ptcupy
def main():
    if os.environ["AUTHOR"] == DEPENDABOT:
        print("dependabot opened this pull request, so its body has no word limit")
        return 0
    held, most = len(os.environ["BODY"].split()), count(LIMIT)
    if held > most:
        print(f"::error::the pull request body holds {held} words, over the {most} that "
              f"{LIMIT} states -- shorten it and save it; the check runs again on the edit")
        return 1
    print(f"the pull request body holds {held} of at most {most} words")
    return 0


# @req> GUARD-75307326@87Uz0X-YLSgW xrtcqw
if __name__ == "__main__":
    sys.exit(main())
