#!/usr/bin/env python3
import argparse
import json
import os
import re
import sys
from pathlib import Path

# @req> REQ-66969682@cz1F6um1nDLN elbjdc
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "elucidate" / "synthesis"))
import release
from reqctl.readings import (
    FOLDER,
    RECORD,
    VERDICTS,
    accepted,
    at_issue,
    digested,
    kept,
    of_corpus,
    prompts,
    records,
    rested,
    sound,
    standing,
    unchanged,
)

from reqctl import baseline, corpus

# @req> pre_pr_agents.reading@O0Qk99QMNGY1 rvwyy7
SPAWNED = {"model": "claude-sonnet-5-5", "effort": "high"}
# @req> pre_pr_agents.searching@dEf23Bzo2ME2 rycimn
SEARCHED = {"model": "claude-sonnet-5-5", "effort": "high"}
# @req+ REQ-17125120@feot1-3cXxVn km2e6r
FITS = 524288
SCRIPT = """export const meta = {
  name: 'reading',
  description: 'Spawn one agent per prompt the script wrote',
  phases: [{ title: 'Read', detail: 'one agent per item, in parallel' }],
}
const readings = [
%s
]
const results = await parallel(readings.map(one => () =>
  agent(one.prompt, { label: one.label, phase: 'Read', model: one.model, effort: one.effort, agentType: one.agentType })))
return {
  spawned: readings.length,
  failed: readings.filter((one, at) => !results[at]).map(one => one.label),
}
"""
# @req- km2e6r


# @req> REQ-85663008@aLQ2O3iMghLv ypzsnn
def named(root, reply):
    if not isinstance(reply, dict):
        return {}
    each = reply.get("criteria")
    groups = [reply.get("lines"), *(each if isinstance(each, list) else [])]
    return {one["file"]: digested(root, one["file"])[1]
            for lines in groups if isinstance(lines, list)
            for one in lines if isinstance(one, dict)
            and isinstance(one.get("file"), str) and one["file"] != "prompt"}


# @req> REQ-18882967@W34Ole45XgJE 7xdgt7
def shown(uid, read):
    return [f"{uid}: {read['verdict']}",
            *([f"    at issue: {read['issue']}"] if read.get("issue") else []),
            *(f"    {line}" if isinstance(line, str)
              else f"    {line['file']}: {line['line']}" for line in read["lines"]),
            *(f"    criterion {at}: {line['file']}: {line['line']}"
              for at, lines in enumerate(read.get("criteria") or [], 1) for line in lines)]


# @req> REQ-99520421@EA982CV9V8L5 veennf
def registered(name):
    plugin = Path(os.path.abspath(__file__)).parents[2] / ".claude-plugin" / "plugin.json"
    if not plugin.is_file():
        return name
    try:
        return f"{json.loads(corpus.read_text(plugin))['name']}:{name}"
    except (ValueError, KeyError, TypeError) as broken:
        # @req> REQ-92715984@izHQzbW23L0y ih4xig
        raise corpus.ReqctlError(f"{plugin} states no plugin name: {broken!r} "
                                 "-- install the plugin again") from broken


# @req> REQ-17125120@feot1-3cXxVn 6ravfp
def workflows(needed, agent, spawned):
    room, packs, held = FITS - len(SCRIPT % ""), [], 0
    for uid, text in needed.items():
        entry = json.dumps({"label": uid, "prompt": text, **spawned,
                            "agentType": agent})
        size = len(entry) + len(",\n")
        if size > room:
            # @req> REQ-92715984@izHQzbW23L0y ckixes
            raise corpus.ReqctlError(
                f"the prompt of {uid} takes {size} bytes of a reading workflow, "
                f"which holds {room} -- cite {uid} over less code")
        if not packs or held + size > room:
            packs.append([])
            held = 0
        packs[-1].append(entry)
        held += size
    return [SCRIPT % ",\n".join(pack) for pack in packs]


# @req> REQ-85663008@aLQ2O3iMghLv ajo3rv
# @req> REQ-18193596@UopUXdRz5j8F dt63ke
def build(args):
    store, root = corpus.load()
    ref = args.base or baseline._default_ref(root)
    # @req> REQ-92715984@izHQzbW23L0y 6l7fzx
    if ref is None:
        raise corpus.ReqctlError("no origin to compare against -- name one with --base")
    built, held, folder = prompts(store, root, ref), records(root), root / FOLDER
    if folder.is_dir():
        for earlier in sorted(folder.iterdir()):
            corpus.remove(earlier)
    needed = {}
    for uid, text in built.items():
        corpus.atomic_write(folder / f"{uid}.md", text)
        read = standing(root, held, text)
        if read:
            print("\n".join(shown(uid, read) + ["    read before from an identical prompt"]))
        elif kept(root, held, text):
            print(f"{uid}: accepted by the owner against an identical prompt -- not read again")
        else:
            needed[uid] = text
            print(f"{uid}: reading needed -- {(FOLDER / uid).as_posix()}.md")
    # @req> REQ-17125120@feot1-3cXxVn v7riys
    # @req> REQ-99520421@EA982CV9V8L5 faw5sx
    for at, script in enumerate(workflows(needed, registered("reading"), SPAWNED), 1):
        corpus.atomic_write(folder / f"workflow-{at}.js", script)
        print(f"reading workflow: {(folder / f'workflow-{at}.js').as_posix()}")
    if not built:
        print("No item was touched.")
    return 0


# @req> REQ-18882967@W34Ole45XgJE w3h7qz
def returned(where, text):
    if not where.exists():
        return None
    try:
        return sound(json.loads(corpus.read_text(where)), text)
    except ValueError:
        return None


# @req> REQ-18882967@W34Ole45XgJE woxofe
def take(_):
    _, root = corpus.load()
    held, folder = records(root), root / FOLDER
    built = sorted(folder.glob("*.md")) if folder.is_dir() else []
    needed = {}
    for where in built:
        # @req> REQ-69173794@fzaCORJxLXi5 grd57x
        uid, text = where.stem, corpus.read_text(where)
        read = standing(root, held, text)
        if read:
            print("\n".join(shown(uid, read)))
            continue
        if kept(root, held, text):
            print(f"{uid}: accepted by the owner against an identical prompt -- not read again")
            continue
        reply, at = where.with_suffix(".json"), corpus.digest(text)
        # @req> REQ-77379732@dFXrgstPkXaL m6bum7
        read = returned(reply, text)
        # @req+ REQ-42425794@U_yD6OqILiVF vbzmow
        was = held.get(at) if isinstance(held.get(at), dict) else {}
        held[at] = {"uid": uid, **(read or {"verdict": None, "lines": []}),
                    **({"files": was["files"]} if "files" in was else {}),
                    **accepted(was)}
        # @req- vbzmow
        print("\n".join(shown(uid, read)) if read else f"{uid}: no verdict")
        # @req> REQ-77379732@dFXrgstPkXaL jpe7lr
        # @req> REQ-69173794@fzaCORJxLXi5 em6cjx
        if read is None or read["verdict"] == "cannot_tell":
            needed[uid] = text
    # @req> REQ-13095275@W9v3hH4NZDqh m4t2gf
    # @req> REQ-77379732@dFXrgstPkXaL ggdqft
    # @req> REQ-69173794@fzaCORJxLXi5 qqtxgc
    for at, script in enumerate(workflows(needed, registered("searching"), SEARCHED), 1):
        corpus.atomic_write(folder / f"searching-{at}.js", script)
        print(f"searching reader needed for {len(needed)} item(s) -- reading workflow: "
              f"{(folder / f'searching-{at}.js').as_posix()}")
    if not built:
        print("No prompt was built.")
    corpus.atomic_write(root / RECORD, json.dumps(held, indent=1, sort_keys=True) + "\n")
    return 0


# @req> REQ-18486982@ovAUIy1DmRVv t5ajde
# @req> REQ-18418155@I0bvaPGAYbZa 6tr2fk
# @req> REQ-18264143@WAQF00ATdLzX hbbevv
# @req> REQ-75334157@N992YetUABCQ 4ennyj
def found(root, criteria, reply, text):
    if not (isinstance(reply, dict) and isinstance(reply.get("verdict"), str)
            and reply["verdict"] in VERDICTS
            and (issue := at_issue(reply)) is not None):
        return None
    met = reply["verdict"] == "satisfied"
    # @req+ REQ-87568267@JmZEPF8Ng69z yuhiou
    each = reply.get("criteria", []) if met and criteria else []
    if not isinstance(each, list) or len(each) != criteria * met:
        return None
    # @req- yuhiou
    groups = [reply.get("lines"), *each]
    # @req> REQ-21983975@PaeNX9-i1wlQ 7p6xlm
    if not all(isinstance(lines, list) and lines and all(
            isinstance(one, dict) and isinstance(one.get("line"), str)
            and one["line"].strip() and isinstance(one.get("file"), str)
            for one in lines) for lines in groups):
        return None
    if met and any(one["file"] != "prompt" and of_corpus(root, one["file"])
                   for lines in groups for one in lines):
        return None
    # @req+ REQ-31024279@Xe1Bgz6PBXqG tjrhg2
    files, standing_lines = {}, []
    for lines in groups if met else []:
        standing_lines.append([])
        for one in lines:
            said, held = (text, None) if one["file"] == "prompt" else digested(root, one["file"])
            if held:
                files[one["file"]] = held
            if said is not None and one["line"].strip() in map(str.strip, said.split("\n")):
                standing_lines[-1].append(one)
        if not standing_lines[-1]:
            return None
    # @req- tjrhg2
    # @req+ REQ-63695714@XMk9dqWRPFJw uk33jt
    groups = standing_lines if met else groups
    return {"verdict": reply["verdict"], "lines": groups[0], "files": files,
            **({"criteria": groups[1:]} if met else {}), **issue}
    # @req- uk33jt


# @req> REQ-18486982@ovAUIy1DmRVv bjxgnk
def searched(_):
    store, root = corpus.load()
    held, folder = records(root), root / FOLDER
    for where in sorted(folder.glob("*.md")) if folder.is_dir() else []:
        uid, text = where.stem, corpus.read_text(where)
        was = held.get(corpus.digest(text))
        if (standing(root, held, text) or kept(root, held, text)
                or not isinstance(was, dict)
                or was.get("verdict") not in (None, "cannot_tell")):
            continue
        try:
            reply = json.loads(corpus.read_text(where.with_suffix(".json")))
        except (ValueError, RecursionError, corpus.ReqctlError):
            reply = None
        read = found(root, len(corpus.find(store, uid).data.get("acceptance_criteria") or []),
                     reply, text)
        was["searching"], was["files"] = read, named(root, reply)
        print("\n".join(shown(uid, read)) if read else f"{uid}: no verdict")
        # @req> REQ-42425794@U_yD6OqILiVF ctdim4
        if accepted(was):
            print(f"{uid}: the owner's acceptance does not count, and this reading does "
                  "not make it count -- accept again")
    corpus.atomic_write(root / RECORD, json.dumps(held, indent=1, sort_keys=True) + "\n")
    return 0


# @req> REQ-42425794@U_yD6OqILiVF xcukbw
# @req> REQ-58972279@TE27xoNYxoQq 7322wn
def accept(args):
    store, root = corpus.load()
    uid = corpus.find(store, args.uid).uid
    # @req+ REQ-93326833@RQp2KSyOF_lP w6daxd
    reason = (args.reason or "").strip()
    if not reason:
        raise corpus.ReqctlError(f"no reason is given for accepting the code as "
                                 f"satisfying {uid} -- give the owner's with --reason")
    # @req- w6daxd
    held, where = records(root), root / FOLDER / f"{uid}.md"
    if not where.is_file():
        raise corpus.ReqctlError(f"no prompt is built for {uid} -- run build on a "
                                 "branch that touches it")
    at = corpus.digest(corpus.read_text(where))
    was = held.get(at) if isinstance(held.get(at), dict) else {}
    files = was.get("files") if isinstance(was.get("files"), dict) else {}
    rests = {name: digested(root, name)[1] for name in files if rested(root, name)}
    held[at] = {"uid": uid, "verdict": None, "lines": [], **was, "accepted": True,
                "reason": reason, "rests": rests}
    corpus.atomic_write(root / RECORD, json.dumps(held, indent=1, sort_keys=True) + "\n")
    print(f"{uid}: accepted by the owner as satisfying the item: {reason}")
    # @req> REQ-79445433@ylMYuvfyLJov npsq7s
    for name in sorted(name for name, then in rests.items() if then is None):
        print(f"{uid}: {name} cannot be read -- the acceptance rests on it as a file "
              "that cannot be read")
    return 0


# @req> REQ-63323162@-dWXL3C-LaxX u37wmy
def quoted(lines, indent):
    said = [part for line in lines
            for part in (line if isinstance(line, str)
                         else f"{line['file']}: {line['line']}").splitlines()]
    fence = "`" * max(3, 1 + max(map(len, re.findall("`+", "\n".join(said))),
                                 default=0))
    return [indent + part for part in (fence, *said, fence)]


# @req> REQ-63323162@-dWXL3C-LaxX xyonaw
# @req> REQ-80563826@LhN5BKyOutx2 wct7v5
def worded(read):
    if not read:
        return "no verdict was returned"
    return read["verdict"].replace("_", " ") + (
        f" -- {read['issue']}" if read.get("issue") else "")


# @req> REQ-63323162@-dWXL3C-LaxX 55rz7r
def reported(_):
    _, root = corpus.load()
    held, folder = records(root), root / FOLDER
    built = sorted(folder.glob("*.md")) if folder.is_dir() else []
    lines = ["### Readings", ""]
    for where in built:
        text = corpus.read_text(where)
        was = held.get(corpus.digest(text))
        lines.append(f"- {where.stem}")
        if not isinstance(was, dict):
            lines.append("  - Reading agent: not read")
            continue
        read = sound(was, text)
        lines += [f"  - Reading agent: {worded(read)}",
                  *(quoted(read["lines"], "    ") if read else [])]
        if "searching" in was:
            gave = was["searching"]
            lines += [f"  - Searching reader: {worded(gave)}",
                      *(quoted(gave["lines"], "    ") if gave else [])]
            for at, each in enumerate((gave or {}).get("criteria") or [], 1):
                lines += [f"    - Acceptance criterion {at}", *quoted(each, "      ")]
            if gave and not unchanged(root, gave.get("files")):
                lines.append("    - A file these lines stand in changed after the "
                             "searching reader read it.")
        elif read is None or read["verdict"] == "cannot_tell":
            lines.append("  - Searching reader: not returned")
        # @req+ REQ-10332610@PHoJmeAqUqB5 bm4vv7
        if accepted(was):
            lines.append("  - The owner accepted the code as satisfying the item"
                         + (f": {was['reason']}" if was.get("reason") else "."))
        # @req- bm4vv7
    if not built:
        lines.append("No prompt was built.")
    print("\n".join(lines))
    return 0


# @req> REQ-18193596@UopUXdRz5j8F rswytl
def main(argv=None):
    # @req> REQ-66969682@cz1F6um1nDLN igabum
    release.compare()
    parsed = argparse.ArgumentParser()
    steps = parsed.add_subparsers(dest="step", required=True)
    steps.add_parser("build").add_argument("--base", metavar="REF")
    steps.add_parser("take")
    steps.add_parser("searched")
    # @req> REQ-42425794@U_yD6OqILiVF upu453
    accepting = steps.add_parser("accept")
    accepting.add_argument("uid")
    # @req> REQ-58972279@TE27xoNYxoQq fpnznd
    accepting.add_argument("--reason")
    # @req> REQ-63323162@-dWXL3C-LaxX xtdpvc
    steps.add_parser("stated")
    args = parsed.parse_args(argv)
    return {"build": build, "take": take, "searched": searched, "accept": accept,
            "stated": reported}[args.step](args)


# @req> REQ-92715984@izHQzbW23L0y qwkkhk
if __name__ == "__main__":
    try:
        sys.exit(main())
    except (corpus.ReqctlError, OSError, UnicodeError) as unreadable:
        sys.exit(f"{Path(__file__).name}: " + " ".join(str(unreadable).split()))
