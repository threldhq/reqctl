---
paths:
  - "**/*.toml"
  - "**/*.json"
  - "**/*.in"
  - "**/requirements*.txt"
  - ".github/CODEOWNERS"
  - ".github/dependabot.yml"
  - ".gitignore"
---

# Files that hold no citation

A lockfile, a dependency manifest or a configuration file holds no citation of
its own, so each requirement and guard whose statement fixes what the file must
contain, or whose rule runs a tool the file configures, cites it whole
(REQ-78788058): `reqctl tag PATH --req UID`, naming no lines. Add no other
holding, and remove none. Where there is no such requirement or guard, stop and
ask the owner to create one.
