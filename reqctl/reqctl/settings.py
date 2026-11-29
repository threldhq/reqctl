import re
import subprocess
import sys
from pathlib import Path

from .baseline import DEFAULT_HEAD, REMOTE, _git
from .corpus import ReqctlError, loads, mapping

SETTINGS = Path("requirements") / "settings.yml"
RESOLVE = ("run `git fetch origin`, then `git remote set-head origin BRANCH`, "
           "then retry")
PINNED = re.compile(r"claude-[a-z]+-([0-9]{1,2})(?:-([0-9]{1,2}))?(-[0-9]{8})?")
DATELESS_FROM = (4, 6)
AGENTS = "elucidate_agents"
NESTED = ("nest each value under its data item, entry and field, as "
          "review_limits: {page_bytes: {quantity: 10485760}}")
# @req+ REQ-87066486@AtzPEAcAbJ1v 7yxrtp
# @req> review_limits@m0AH5ohPl52k ulaguu
REVIEW_LIMITS = {
    "fetch_attempts": {"quantity": 3},
    "fetch_seconds": {"quantity": 60},
    "page_bytes": {"quantity": 5242880},
    "redirects": {"quantity": 5},
    "summary_lines": {"quantity": 10},
}
# @req> challenge_bounds@M9O-R5iFxL52 j6wvnl
CHALLENGE_BOUNDS = {
    "agent_ceiling": {"quantity": 150},
    "floor_k": {"quantity": 10},
    "judge_bound": {"quantity": 45},
    "judge_group": {"quantity": 20},
    "recall_batch": {"quantity": 40},
}
# @req> elucidate_agents@n9BNBtOe7I6g uyqkbs
ELUCIDATE_AGENTS = {
    "best_in_class": {"model": "claude-sonnet-5-5", "effort": "high"},
    "coverage": {"model": "claude-sonnet-5-5", "effort": "high"},
    "recall": {"model": "claude-sonnet-5-5", "effort": "medium"},
    "judge": {"model": "claude-opus-5-5", "effort": "high"},
}
# @req> portal_token_permissions@vjGyU5xrFJwz xjvwbq
PORTAL_TOKEN_PERMISSIONS = {
    "actions": {"access": "read and write"},
    "contents": {"access": "read"},
    "pull_requests": {"access": "read"},
}
# @req> uncited_code@unpaxg37rwqQ ishqik
UNCITED_CODE = {
    "check": {"mode": "off"},
}
SHIPPED = {"review_limits": REVIEW_LIMITS, "challenge_bounds": CHALLENGE_BOUNDS,
           AGENTS: ELUCIDATE_AGENTS,
           "portal_token_permissions": PORTAL_TOKEN_PERMISSIONS,
           "uncited_code": UNCITED_CODE}
# @req- 7yxrtp
MODES = ("off", "all", "changed_lines", "ratchet")


def path(root):
    return Path(root) / SETTINGS


def pinned(value):
    found = PINNED.fullmatch(value)
    return bool(found) and ((int(found[1]), int(found[2] or 0)) >= DATELESS_FROM) != bool(found[3])


# @req> REQ-32331515@Nn3qX9jMrAU- 3edonq
def _default(root):
    # @req+ REQ-59386361@F-O0-LkVImZp hrne7r
    listed = _git(root, "remote")
    if listed.returncode:
        # @req> REQ-30898926@Vu28eWaG_1mE b7ra2k
        raise ReqctlError(f"cannot read the remotes, so which branch carries "
                          f"{SETTINGS.as_posix()} cannot be told -- repair the "
                          "remote configuration (`git remote -v` shows it), "
                          "then retry")
    # @req- hrne7r
    # @req> REQ-42769459@PEHGcJEv0iZn uudt7s
    if REMOTE not in listed.stdout.split():
        return None
    # @req+ REQ-90925260@HE5ixr7yRNYj v6dr4q
    named = _git(root, "symbolic-ref", "-q", DEFAULT_HEAD)
    if named.returncode:
        # @req> REQ-30898926@Vu28eWaG_1mE iqkqgb
        raise ReqctlError(f"origin names no default branch, so which branch "
                          f"carries {SETTINGS.as_posix()} cannot be told -- "
                          f"{RESOLVE}")
    ref = named.stdout.strip()
    if _git(root, "rev-parse", "-q", "--verify", f"{ref}^{{commit}}").returncode:
        # @req> REQ-30898926@Vu28eWaG_1mE tohovp
        raise ReqctlError(f"{ref} names no commit here, so {SETTINGS.as_posix()} "
                          f"cannot be read as the default branch carries it -- "
                          f"{RESOLVE}")
    return ref
    # @req- v6dr4q


def _leaves(held, shipped, at):
    if not isinstance(held, dict) or not isinstance(shipped, dict):
        yield at, held, shipped
        return
    # @req> REQ-99278123@vBQXVC8aZZp3 moafaq
    if not held and at:
        yield at, held, shipped
    for key, value in held.items():
        yield from _leaves(value, shipped.get(key, {}), (*at, key))


def faults(document):
    if document is None:
        return []
    # @req> REQ-99278123@vBQXVC8aZZp3 fv2afe
    if not isinstance(document, dict):
        return [f"{document!r} names no value a settings file may replace -- "
                f"{NESTED}"]
    found = []
    for at, value, shipped in _leaves(document, SHIPPED, ()):
        key = ".".join(map(str, at))
        # @req> REQ-99278123@vBQXVC8aZZp3 ck7iqy
        if isinstance(shipped, dict):
            found.append(f"{key} names no value a settings file may replace -- "
                         f"{NESTED}")
        # @req> REQ-78887253@ZroFZuS_zv0q 33gi6b
        elif type(value) is not type(shipped):
            # @req> REQ-30898926@Vu28eWaG_1mE aq4jso
            found.append(f"{key}: {value!r} is not of the YAML type of the "
                         f"{shipped!r} the product ships -- state a value of "
                         "that type, on the default branch")
        # @req> REQ-96727029@rK6NcCslzP2S hrxovc
        elif at == ("uncited_code", "check", "mode") and value not in MODES:
            found.append(f"{key}: {value!r} is not a mode -- state off, all, "
                         "changed_lines or ratchet")
        # @req> REQ-21585959@QkioE_Ciddeh q7jgw2
        elif at[-1] == "quantity" and value < 1:
            # @req> REQ-30898926@Vu28eWaG_1mE c6k5gb
            found.append(f"{key}: {value!r} is not a whole number of at least "
                         "one -- state one, on the default branch")
        # @req> REQ-15362279@YwMnA4sMLpfF 5pi6tp
        # @req> REQ-82356895@juJepJj5Wt1K rtqqce
        elif at[-1] == "model" and not pinned(value):
            found.append(f"{key}: {value!r} is not a pinned model ID, such as "
                         "claude-opus-5-5")
    # @req+ REQ-59792666@dkbVbhN0Y4FS sspl2m
    # @req> REQ-96661837@HbvreaRTySWH 4iahip
    for entry, fields in mapping(document, AGENTS).items():
        if (isinstance(fields, dict) and {"model", "effort"} & fields.keys()
                and not (fields.get("model") and fields.get("effort"))):
            found.append(f"{AGENTS}.{entry} states a model without an effort, "
                         "or an effort without a model -- state both")
    # @req- sspl2m
    return found


# @req> REQ-34403718@OXYW6pAY1oxO 7tnuse
def read(root):
    # @req+ REQ-32331515@Nn3qX9jMrAU- 7jdohw
    ref = _default(root)
    # @req> REQ-42769459@PEHGcJEv0iZn mfrzc7
    if ref is None:
        # @req> REQ-61913729@l83yLZOu5DOF mcv23n
        print("reqctl uses the values it ships, because this repository has "
              "no remote named origin", file=sys.stderr)
        return None, {}
    named = SETTINGS.as_posix()
    where = f"{ref.removeprefix('refs/remotes/')}:{named}"
    listed = _git(root, "ls-tree", ref, "--", named)
    # @req> REQ-29005932@BIHyox0VxBlI v2mmft
    if listed.returncode:
        # @req> REQ-30898926@Vu28eWaG_1mE 2omnbm
        raise ReqctlError(f"cannot read the tree {ref} names, so whether it "
                          f"holds {named} cannot be told: "
                          f"{listed.stderr.strip()} -- run `git fetch origin`, "
                          "then retry")
    # @req> REQ-31526771@dzOAej5vGh2Y wa4iuz
    if not listed.stdout.strip():
        return where, {}
    shown = subprocess.run(["git", "-C", str(root), "show", f"{ref}:{named}"],
                           capture_output=True)
    # @req> REQ-29005932@BIHyox0VxBlI s4pa57
    if shown.returncode:
        # @req> REQ-30898926@Vu28eWaG_1mE vocmcm
        raise ReqctlError(f"{where} cannot be read: "
                          f"{shown.stderr.decode(errors='replace').strip()} -- "
                          "restore the file on the default branch")
    # @req+ REQ-29005932@BIHyox0VxBlI 7sttya
    try:
        text = shown.stdout.decode()
    except UnicodeDecodeError as error:
        # @req> REQ-30898926@Vu28eWaG_1mE rqx46d
        raise ReqctlError(f"{where} is not valid UTF-8 -- save the file as UTF-8 "
                          "on the default branch") from error
    # @req- 7sttya
    # @req> REQ-29005932@BIHyox0VxBlI mgfbvw
    # @req> REQ-68584350@s08mja7Odcar 4qvm4j
    document = loads(text, where, spellings=False)
    # @req- 7jdohw
    found = faults(document)
    # @req> REQ-99278123@vBQXVC8aZZp3 lcnls5
    # @req> REQ-78887253@ZroFZuS_zv0q iywc46
    # @req> REQ-21585959@QkioE_Ciddeh blmk44
    # @req> REQ-15362279@YwMnA4sMLpfF fxnobd
    # @req> REQ-59792666@dkbVbhN0Y4FS txoz2e
    if found:
        # @req> REQ-30898926@Vu28eWaG_1mE jg7ukv
        raise ReqctlError(f"{where} cannot be used -- correct it on the "
                          "default branch:\n"
                          + "\n".join(f"  {fault}" for fault in found))
    return where, {".".join(at): value
                   for at, value, _ in _leaves(document or {}, SHIPPED, ())}


# @req> REQ-40447106@_7d9O2HDnoPr jyttul
# @req> REQ-31526771@dzOAej5vGh2Y ncvzwe
def table(stated, item):
    return {entry: {field: stated.get(f"{item}.{entry}.{field}", value)
                    for field, value in fields.items()}
            for entry, fields in SHIPPED[item].items()}


def quantities(stated, item):
    return {entry: fields["quantity"]
            for entry, fields in table(stated, item).items()}
