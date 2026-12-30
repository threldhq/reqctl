#!/usr/bin/env python3
import argparse
import difflib
import json
import os
import re
import sys
from pathlib import Path

# @req> REQ-66969682@cz1F6um1nDLN elbjdc
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "elucidate" / "synthesis"))
import release
from reqctl.merges import Merges
from reqctl.readings import (
    FOLDER,
    RECORD,
    UNREAD,
    VERDICTS,
    acceptances,
    accepted,
    against,
    at_issue,
    digested,
    filed,
    kept,
    last,
    of_corpus,
    prompt_digests,
    prompts,
    records,
    rested,
    sound,
    standing,
    taken,
    unchanged,
    wording,
)

from reqctl import baseline, cite, corpus

HEAD = FOLDER / "head"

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


# @req> REQ-85663008@_f7HN9KOqkI- ypzsnn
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


def touched(args):
    store, root = corpus.load()
    ref = args.base or baseline._default_ref(root)
    # @req> REQ-92715984@izHQzbW23L0y ad4tbv
    if ref is None:
        raise corpus.ReqctlError("no origin to compare against -- name one with --base")
    return store, root, prompts(store, root, ref)


# @req> REQ-56883985@mfHZm-LdtD7- ua6x7y
def counted(store, root, merges, held, uid, text):
    if number := filed(root, held, text):
        print(f"{uid}: the recorded issue #{number} counts -- ask the owner nothing about the "
              "fault it holds")
        return True
    causes = [cause for _, cause in acceptances(store, root, merges, held, uid, text)]
    if None in causes:
        print(f"{uid}: the owner's acceptance counts again after a merge of origin's default "
              "branch -- ask the owner nothing about it")
        return True
    if unread := any(UNREAD in cause for cause in causes):
        print(f"{uid}: this reading is of the tree as it stood before a later commit, so it does "
              "not make the owner's acceptance count -- build and read again before you ask")
    return unread


# @req> REQ-85663008@_f7HN9KOqkI- ajo3rv
# @req> REQ-18193596@fOV4fAfb6wph dt63ke
def build(args):
    _, root, built = touched(args)
    held, folder = records(root), root / FOLDER
    if folder.is_dir():
        for earlier in sorted(folder.iterdir()):
            corpus.remove(earlier)
    # @req> REQ-42425794@kH6UyKxI05Jq s3j5ne
    corpus.atomic_write(root / HEAD, cite._git(root, "rev-parse", "HEAD"))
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
    store, root = corpus.load()
    held, folder, merges = records(root), root / FOLDER, Merges(root)
    built = sorted(folder.glob("*.md")) if folder.is_dir() else []
    # @req> REQ-42425794@kH6UyKxI05Jq d2nbmi
    head = corpus.read_text(root / HEAD).strip() if (root / HEAD).is_file() else None
    needed, unsettled, again = {}, {}, any(folder.glob("searching-*.js"))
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
        # @req+ REQ-42425794@kH6UyKxI05Jq vbzmow
        was = held.get(at) if isinstance(held.get(at), dict) else {}
        if read is None and again and "searching" in was:
            print(f"{uid}: its searching reader's reply is taken already")
            continue
        # @req> REQ-44390140@c_fr4hx9wrZQ f4sa6f
        held[at] = {"uid": uid, "head": head, **(read or {"verdict": None, "lines": []}),
                    **{key: was[key] for key in ("files", "filed") if key in was},
                    **accepted(was)}
        # @req- vbzmow
        print("\n".join(shown(uid, read)) if read else f"{uid}: no verdict")
        # @req> REQ-77379732@dFXrgstPkXaL jpe7lr
        # @req> REQ-69173794@fzaCORJxLXi5 em6cjx
        if read is None or read["verdict"] == "cannot_tell":
            needed[uid] = text
        elif read["verdict"] != "satisfied":
            unsettled[uid] = text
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
    # @req> REQ-56883985@mfHZm-LdtD7- myeme6
    for uid, text in unsettled.items():
        counted(store, root, merges, held, uid, text)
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
    held, folder, merges, taken = records(root), root / FOLDER, Merges(root), {}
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
        if read is None or read["verdict"] != "satisfied":
            taken[uid] = text
    corpus.atomic_write(root / RECORD, json.dumps(held, indent=1, sort_keys=True) + "\n")
    # @req> REQ-56883985@mfHZm-LdtD7- nvnhdq
    # @req> REQ-42425794@kH6UyKxI05Jq p34jiq
    for uid, text in taken.items():
        if (not counted(store, root, merges, held, uid, text)
                and against(held, text)):
            print(f"{uid}: the owner's acceptance does not count, and this reading does "
                  "not make it count -- accept again")
    return 0


def prompted(root, held, uid):
    where = root / FOLDER / f"{uid}.md"
    if not where.is_file():
        raise corpus.ReqctlError(f"no prompt is built for {uid} -- run build on a "
                                 "branch that touches it")
    text = corpus.read_text(where)
    was = held.get(corpus.digest(text))
    was = was if isinstance(was, dict) else {}
    return text, was, {name: digested(root, name)[1] for name in corpus.mapping(was, "files")
                       if rested(root, name)}


def added(was, now):
    rows = now.split("\n")
    matcher = difflib.SequenceMatcher(None, was.split("\n"), rows, autojunk=False)
    return {at + 1: rows[at].strip() for tag, _, _, first, last in matcher.get_opcodes()
            if tag != "equal" for at in range(first, last)}


# @req> REQ-54290034@MQOMwkqJNIV4 h6337o
def changed_by_branch(root, merges, uid, read, text):
    compared, here = cite.compare(root, merges.default), merges.here
    if cites := sorted(row["path"] for row in (*compared["citations"], *compared["files"])
                       if row["uid"] == uid and {"added", "re-pinned"} & {*row["state"]}):
        return f"the branch adds or re-pins a citation of it in {', '.join(cites)}"
    fork = merges.tree(compared["base"])
    cited = {**taken(uid, here.citations, here.reach),
             **dict.fromkeys(corpus.mapping(here.item(uid), corpus.WHOLE_FILES))}
    for one in read["lines"]:
        place, line = ("prompt", one) if isinstance(one, str) else (one["file"], one["line"])
        paths = cited if place == "prompt" else {
            Path(os.path.relpath(root / place, root)).as_posix(): None}
        said = text if place == "prompt" else here.read(place)
        rows = {row.strip() for row in (said or "").split("\n")}
        parts = {part.strip() for part in line.split("\n")} - {""}
        if said is not None and not all(any(part in row for row in rows) for part in parts):
            return (f"a line that shows the verdict does not stand in `{place}`, so whether the "
                    f"branch changed it cannot be told: {line.strip()}")
        for path, numbers in paths.items():
            now = here.read(path)
            if now is None:
                if (root / path).is_file() and fork.blobs.get(path) == cite._git(
                        root, "hash-object", "--", path).strip():
                    continue
                return (f"{path} cannot be read, so whether the branch changed a line of it that "
                        f"shows the verdict cannot be told: {line.strip()}")
            if any(part == row if part in rows else part in row
                   for at, row in added(fork.read(path) or "", now).items()
                   if numbers is None or at in numbers for part in parts):
                return (f"the branch adds or changes a line of {path} that shows the verdict: "
                        f"{line.strip()}")
    return None


# @req> REQ-44390140@c_fr4hx9wrZQ b74e2u
def file_issue(args):
    store, root = corpus.load()
    uid, held, merges = corpus.find(store, args.uid).uid, records(root), Merges(root)
    if args.number < 1:
        raise corpus.ReqctlError(f"#{args.number} is no issue -- give the number of the issue that "
                                 "holds the fault")
    text, was, rests = prompted(root, held, uid)
    read = last(was, text)
    if read is None or read["verdict"] != "not_satisfied":
        raise corpus.ReqctlError(f"no verdict of not satisfied is taken for {uid} against the "
                                 "prompt built for it -- run take or searched, or ask the owner")
    if merges.default is None:
        raise corpus.ReqctlError("no remote is named origin, so what its default branch holds "
                                 "cannot be told -- add it with `git remote add origin URL`")
    # @req> REQ-54290034@MQOMwkqJNIV4 uyyvjl
    if cause := changed_by_branch(root, merges, uid, read, text):
        raise corpus.ReqctlError(f"no issue is recorded for {uid}: {cause} -- fix the code, or ask "
                                 "the owner")
    was["filed"] = {"issue": args.number, "rests": rests}
    corpus.atomic_write(root / RECORD, json.dumps(held, indent=1, sort_keys=True) + "\n")
    counted(store, root, merges, held, uid, text)
    return 0


# @req> REQ-42425794@kH6UyKxI05Jq xcukbw
# @req> REQ-58972279@TE27xoNYxoQq 7322wn
def accept(args):
    store, root = corpus.load()
    item = corpus.find(store, args.uid)
    uid = item.uid
    # @req+ REQ-93326833@RQp2KSyOF_lP w6daxd
    reason = (args.reason or "").strip()
    if not reason:
        raise corpus.ReqctlError(f"no reason is given for accepting the code as "
                                 f"satisfying {uid} -- give the owner's with --reason")
    # @req- w6daxd
    held = records(root)
    text, was, rests = prompted(root, held, uid)
    at = corpus.digest(text)
    if (carried := accepted(was)).get("prompt", at) != at:
        held[corpus.digest(carried)] = {"uid": uid, **carried}
    for earlier in against(held, text):
        del earlier["accepted"]
    # @req+ REQ-80759914@A_Llut5fJxHt xci43b
    read = last(was, text) or {"verdict": None, "lines": []}
    # @req> REQ-53932218@nwrt4YZooIcD xolw4j
    # @req> REQ-48201419@XQdqCiZAh7Az blgze4
    held[at] = {"uid": uid, "verdict": None, "lines": [], **was, "accepted": True,
                "reason": reason, "rests": rests, "prompt": at, "carried": None,
                "commit": cite._git(root, "rev-parse", "HEAD").strip(),
                "wording": wording(item),
                "digests": prompt_digests(store, root, uid, text),
                "reading": {key: read[key] for key in ("verdict", "lines", "criteria", "issue")
                            if key in read}}
    # @req- xci43b
    corpus.atomic_write(root / RECORD, json.dumps(held, indent=1, sort_keys=True) + "\n")
    print(f"{uid}: accepted by the owner as satisfying the item: {reason}")
    # @req> REQ-79445433@ylMYuvfyLJov npsq7s
    for name in sorted(name for name, then in rests.items() if then is None):
        print(f"{uid}: {name} cannot be read -- the acceptance rests on it as a file "
              "that cannot be read")
    return 0


# @req> REQ-63323162@oqZWbBwgcGlA u37wmy
def quoted(lines, indent):
    said = [part for line in lines
            for part in (line if isinstance(line, str)
                         else f"{line['file']}: {line['line']}").splitlines()]
    fence = "`" * max(3, 1 + max(map(len, re.findall("`+", "\n".join(said))),
                                 default=0))
    return [indent + part for part in (fence, *said, fence)]


# @req> REQ-63323162@oqZWbBwgcGlA xyonaw
# @req> REQ-80563826@fPMxtWt5CJ_u wct7v5
def worded(read):
    if not read:
        return "no verdict was returned"
    return read["verdict"].replace("_", " ") + (
        f" -- {read['issue']}" if read.get("issue") else "")


# @req> REQ-63323162@oqZWbBwgcGlA 55rz7r
def reported(args):
    store, root, built = touched(args)
    held, merges = records(root), Merges(root)
    lines, verdicts, counting, issues = ["### Readings", ""], {}, 0, []
    # @req+ REQ-51001407@GvpZAKZF85ji hasgvw
    for uid, text in built.items():
        was = held.get(corpus.digest(text))
        was = was if isinstance(was, dict) else {}
        # @req+ REQ-66893176@V9DAQlt8yi8g mays4b
        read, final = sound(was, text), last(was, text) or {}
        verdicts[uid] = (final.get("verdict") if final.get("verdict") != "satisfied"
                         or standing(root, held, text) else None)
        # @req- mays4b
        lines += [f"- {uid}", f"  - Reading agent: {worded(read) if was else 'not read'}",
                  *(quoted(read["lines"], "    ") if read else [])]
        if "searching" in was:
            lines += [f"  - Searching reader: {worded(final)}",
                      *(quoted(final["lines"], "    ") if final else [])]
            for at, each in enumerate(final.get("criteria") or [], 1):
                lines += [f"    - Acceptance criterion {at}", *quoted(each, "      ")]
            if final and not unchanged(root, final.get("files")):
                lines.append("    - A file these lines stand in changed after the "
                             "searching reader read it.")
        elif was and (read is None or read["verdict"] == "cannot_tell"):
            lines.append("  - Searching reader: not returned")
        # @req> REQ-10332610@PasOmU-vFPCg 356kqr
        # @req> REQ-53124994@w1dpyrf-mrY8 6n7nbe
        # @req> REQ-83866154@cMu_MhyJCIu_ cwlojy
        # @req> REQ-66893176@V9DAQlt8yi8g 5xwl42
        # @req> REQ-65477188@mKbEj2Nwoz2i uls754
        for one, cause in acceptances(store, root, merges, held, uid, text):
            reason = one.get("reason") or "no reason was recorded"
            if cause:
                lines += [f"  - An acceptance by the owner has lapsed: {reason}",
                          f"    - Cause: {cause}"]
                continue
            counting += 1
            lines.append(f"  - The owner accepted the code as satisfying the item: {reason}")
            if carried := one.get("carried"):
                lines += [("    - Carried over a merge of origin's default branch; the commit "
                           f"recorded with the acceptance is {one['commit']}"),
                          *(f"    - At issue {when}: {given['issue']}" for when, given in
                            (("when accepted", one["reading"]), ("when carried", carried))
                            if given.get("issue"))]
        # @req> REQ-66893176@V9DAQlt8yi8g 55kfbh
        if number := filed(root, held, text):
            issues.append(f"{uid} in #{number}")
            lines.append(f"  - Issue #{number} holds the fault, as one that origin's default "
                         "branch already holds")
    if not built:
        lines.append("No item was touched.")
    # @req- hasgvw
    print("\n".join(lines))
    # @req+ REQ-66893176@V9DAQlt8yi8g dz46k7
    tally = ", ".join(f"{list(verdicts.values()).count(verdict)} "
                      f"{(verdict or 'no verdict').replace('_', ' ')}"
                      for verdict in (*VERDICTS, None))
    unsatisfied = [uid for uid, verdict in verdicts.items() if verdict != "satisfied"]
    print(f"Readings: {tally}; {counting} acceptance(s) by the owner count; not read as "
          f"satisfied: {', '.join(unsatisfied) or 'none'}; faults origin's default branch "
          f"already holds: {', '.join(issues) or 'none'}", file=sys.stderr)
    # @req- dz46k7
    return 0


# @req> REQ-18193596@fOV4fAfb6wph rswytl
def main(argv=None):
    # @req> REQ-66969682@cz1F6um1nDLN igabum
    release.compare()
    parsed = argparse.ArgumentParser()
    steps = parsed.add_subparsers(dest="step", required=True)
    steps.add_parser("build").add_argument("--base", metavar="REF")
    steps.add_parser("take")
    steps.add_parser("searched")
    # @req> REQ-42425794@kH6UyKxI05Jq upu453
    accepting = steps.add_parser("accept")
    accepting.add_argument("uid")
    # @req> REQ-58972279@TE27xoNYxoQq fpnznd
    accepting.add_argument("--reason")
    # @req> REQ-63323162@oqZWbBwgcGlA xtdpvc
    steps.add_parser("stated").add_argument("--base", metavar="REF")
    # @req+ REQ-44390140@c_fr4hx9wrZQ niocmo
    filing = steps.add_parser("issue")
    filing.add_argument("uid")
    filing.add_argument("number", type=int)
    # @req- niocmo
    args = parsed.parse_args(argv)
    return {"build": build, "take": take, "searched": searched, "accept": accept,
            "issue": file_issue, "stated": reported}[args.step](args)


# @req> REQ-92715984@izHQzbW23L0y qwkkhk
if __name__ == "__main__":
    try:
        sys.exit(main())
    except (corpus.ReqctlError, OSError, UnicodeError) as unreadable:
        sys.exit(f"{Path(__file__).name}: " + " ".join(str(unreadable).split()))
