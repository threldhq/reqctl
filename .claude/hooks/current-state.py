#!/usr/bin/env python3
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NAMED = re.compile(r"current-state issue\s+is\s+#(\d+)")
SECONDS = 30


# @req> GUARD-12903781@T_llmuK_AirZ 7me25r
def stated():
    try:
        named = NAMED.search((ROOT / "CLAUDE.md").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as broken:
        return f"CLAUDE.md could not be read for the current-state issue: {broken}"
    if not named:
        return "CLAUDE.md names no current-state issue."
    number = named[1]
    try:
        found = subprocess.run(
            ["gh", "api", f"repos/{{owner}}/{{repo}}/issues/{number}", "--jq", '.body // ""'],
            cwd=ROOT, capture_output=True, encoding="utf-8", timeout=SECONDS, check=True)
    except subprocess.CalledProcessError as refused:
        why = refused.stderr.strip() or refused
    except (OSError, UnicodeDecodeError, subprocess.TimeoutExpired) as broken:
        why = broken
    else:
        return (f"The body of the current-state issue, #{number}, as it stands now:\n\n"
                f"{found.stdout}")
    return f"The body of the current-state issue, #{number}, could not be read: {why}"


# @req> GUARD-12903781@T_llmuK_AirZ lwfmpo
if __name__ == "__main__":
    print(stated())
