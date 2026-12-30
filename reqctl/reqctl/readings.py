import functools
import json
import os
import re
import subprocess
from pathlib import Path

from . import cite, corpus, graph, validate
from .merges import Merges

# @req> reading_verdicts@HpeJsZ_Iw3sd 6k34lr
VERDICTS: dict[str, dict] = {"satisfied": {}, "not_satisfied": {}, "cannot_tell": {}}
# @req> REQ-18193596@fOV4fAfb6wph pbcpee
OWN = re.compile(r"(text|acceptance criteria|value|entries)\s{2,}")
MEASURE = re.compile(r"(unit|value type)\s{2,}")
# @req> REQ-18193596@fOV4fAfb6wph vibeld
NAMED = ("parameters", "concepts")
ROW = re.compile(r"^(  \S+  .*?)(?:   [A-Z]+ -- not approved)?"
                 r"(?:   SUSPECT -- reread, then revise \S+ --ack \S+)?$((?:\n {6}.*)*)", re.M)
FOLDER = Path(".reqctl") / "readings"
RECORD = Path(".reqctl") / "readings.json"
PASS = Path(".reqctl") / "pass.json"
LAYOUT = "layout"
UNREAD = "the item was not read again since"
UNSTATED = ("assessed", "relations", "status", corpus.CITATION_LIST, corpus.WHOLE_FILES)


# @req> REQ-18193596@fOV4fAfb6wph ctq62o
def printed(uid):
    try:
        done = subprocess.run(["reqctl", "context", uid], capture_output=True,
                              text=True, check=False)
    except OSError as absent:
        # @req> REQ-92715984@izHQzbW23L0y itq5hu
        raise corpus.ReqctlError(f"cannot run reqctl: {absent.strerror} -- install "
                                 "reqctl or put it on PATH") from absent
    if done.returncode:
        # @req> REQ-92715984@izHQzbW23L0y tk2onc
        raise corpus.ReqctlError(done.stderr.strip()
                                 or f"reqctl context {uid} exited {done.returncode}")
    return done.stdout


# @req> REQ-18193596@fOV4fAfb6wph iiyl4x
def stated(uid):
    head, *blocks = printed(uid).split("\n\n")
    lines = [line for line in head.split("\n") if OWN.match(line) or MEASURE.match(line)]
    if not lines:
        # @req> REQ-92715984@izHQzbW23L0y p2ylmq
        raise corpus.ReqctlError(f"reqctl context {uid} printed no text, acceptance "
                                 "criteria, value or entries -- install the reqctl "
                                 "release this plugin ships with")
    for block in blocks:
        title, _, body = block.strip("\n").partition("\n")
        named = title in NAMED and [row + entries for row, entries in ROW.findall(body)]
        if named:
            lines += ["", title, *named]
    return lines


def constraining(store, uid):
    lines = []
    for other in sorted(item.uid for item in corpus.items(store)
                        if item.data.get("status") == "approved"
                        and corpus.mapping(item.data, "relations").get(uid) == "constrains"):
        head = printed(other).split("\n\n")[0]
        lines += ["", f"CONSTRAINED BY {other}",
                  *(line for line in head.split("\n") if OWN.match(line))]
    return lines


# @req> REQ-18193596@fOV4fAfb6wph tkgt6p
def taken(uid, citations, reach):
    wanted = {}
    for held in citations.values():
        if held["uid"] != uid:
            continue
        wanted.setdefault(held["path"], set()).update(held["lines"])
        for path, line in reach.reached(held["path"], held["lines"]):
            wanted.setdefault(path, set()).add(line)
    marks = {(held["path"], line) for held in citations.values()
             for line in held["marks"]}
    return {path: sorted(line for line in lines if (path, line) not in marks)
            for path, lines in wanted.items()}


# @req> REQ-18193596@fOV4fAfb6wph wr2xfv
def code(root, uid, files, citations, reach, texts):
    lines = []
    for path, numbers in sorted(taken(uid, citations, reach).items()):
        if texts.get(path) is None:
            # @req> REQ-92715984@izHQzbW23L0y vdqdoy
            raise corpus.ReqctlError(f"cannot read {path}, which a citation of {uid} "
                                     "takes in -- make the file readable as UTF-8")
        said = texts[path].split("\n")
        lines += ["", f"=== {path} ==="]
        for at, number in enumerate(numbers):
            if at and number != numbers[at - 1] + 1:
                lines.append("-----")
            lines.append(said[number - 1])
    for path in sorted(files):
        if (root / path).is_file():
            lines += ["", f"=== {path} ===", corpus.read_text(root / path).rstrip("\n")]
    return lines


# @req> REQ-18193596@fOV4fAfb6wph 3qt2h3
# @req> REQ-18762283@JyCgM1cYyhgc p3h6ie
# @req> REQ-13632010@magDohgvXtNz mkchz3
def prompt(store, root, uid, tree):
    files = corpus.mapping(corpus.find(store, uid).data, corpus.WHOLE_FILES)
    held = code(root, uid, files, tree.citations, tree.reach, tree.texts)
    mark = corpus.digest("\n".join(held))
    # @req> REQ-18882967@W34Ole45XgJE mvuxix
    reply = (root / FOLDER / f"{uid}.json").as_posix()
    return "\n".join([
        f"ITEM {uid}", *stated(uid), *constraining(store, uid), "",
        f"CODE STARTS {mark}", *held, f"CODE ENDS {mark}", "", "RETURN",
        (f"Write your reply to {reply}, in the shape "
         f"your definition states, with verdict one of {', '.join(VERDICTS)}."),
        ""]).replace("\r\n", "\n").replace("\r", "\n")


# @req> REQ-85663008@_f7HN9KOqkI- feayaa
def records(root):
    where = root / RECORD
    if not where.exists():
        return {}
    try:
        held = json.loads(corpus.read_text(where))
    except ValueError as broken:
        # @req> REQ-92715984@izHQzbW23L0y bowzly
        raise corpus.ReqctlError(f"{RECORD.as_posix()} does not read as JSON: "
                                 f"{broken} -- delete the file") from broken
    if not isinstance(held, dict):
        # @req> REQ-92715984@izHQzbW23L0y obtuoc
        raise corpus.ReqctlError(f"{RECORD.as_posix()} is not a JSON object "
                                 "-- delete the file")
    return held


# @req> REQ-85663008@_f7HN9KOqkI- uuafux
def standing(root, held, text):
    was = held.get(corpus.digest(text))
    read = sound(was, text)
    if read and read["verdict"] == "satisfied":
        return read
    found = was.get("searching") if isinstance(was, dict) else None
    if (isinstance(found, dict) and found.get("verdict") == "satisfied"
            and unchanged(root, found.get("files"))):
        return found
    return None


# @req> REQ-18418155@I0bvaPGAYbZa o753d5
def digested(root, name):
    try:
        place, top = (root / name).resolve(), root.resolve()
        if (not place.is_relative_to(top) or place.is_relative_to(top / FOLDER.parent)
                or place.is_relative_to(corpus.folder_for(top, "requirement").parent)):
            return None, None
        text = corpus.read_text(place)
    except (corpus.ReqctlError, OSError, ValueError):
        return None, None
    return text, corpus.digest(text)


def of_corpus(root, name):
    folder = corpus.folder_for(root, "requirement").parent
    try:
        return (root / name).resolve().is_relative_to(folder.resolve())
    except (OSError, ValueError):
        return Path(os.path.normpath(root / name)).is_relative_to(os.path.normpath(folder))


def rested(root, name):
    try:
        place, top = (root / name).resolve(), root.resolve()
    except (OSError, ValueError):
        return True
    return (place.is_relative_to(top) and not place.is_relative_to(top / FOLDER.parent)
            and not of_corpus(root, name))


def unchanged(root, files):
    return isinstance(files, dict) and all(
        was and digested(root, name)[1] == was for name, was in files.items())


# @req> REQ-85663008@_f7HN9KOqkI- rb3uzl
# @req> REQ-42425794@kH6UyKxI05Jq hnwtj2
def kept(root, held, text):
    return any(resting(root, was) for was in against(held, text))


def against(held, text):
    at = corpus.digest(text)
    return [was for key, was in held.items() if accepted(was) and was.get("prompt", key) == at]


# @req> REQ-44390140@c_fr4hx9wrZQ uadyx3
def filed(root, held, text):
    was = corpus.mapping(corpus.mapping(held, corpus.digest(text)), "filed")
    return was.get("issue") if resting(root, was) else None


def resting(root, was):
    rests = was.get("rests")
    return isinstance(rests, dict) and all(
        digested(root, name)[1] == then for name, then in rests.items())


# @req> REQ-18882967@W34Ole45XgJE vlryx4
# @req> REQ-12678136@0uDF0n6a2v1j aezlzi
# @req> REQ-27227735@7V5PywZWMbkg w6tflb
def sound(held, text):
    said = {line.strip() for line in text.split("\n")}
    if not (isinstance(held, dict) and isinstance(held.get("verdict"), str)
            and held["verdict"] in VERDICTS
            and isinstance(held.get("lines"), list) and held["lines"]
            and all(isinstance(line, str) and line.strip() in said - {""}
                    for line in held["lines"])
            and (issue := at_issue(held)) is not None):
        return None
    return {"verdict": held["verdict"], "lines": held["lines"], **issue}


def at_issue(reply):
    if reply["verdict"] == "satisfied":
        return {}
    said = reply.get("issue")
    if not isinstance(said, str) or not said.strip() or "\n" in said.strip():
        return None
    return {"issue": said.strip()}


# @req> REQ-42425794@kH6UyKxI05Jq 2sqtfv
def accepted(was):
    if not (isinstance(was, dict) and was.get("accepted") is True):
        return {}
    return {key: was[key] for key in ("accepted", "reason", "rests", "commit", "wording",
                                      "digests", "reading", "prompt", "carried")
            if key in was}


def last(was, text):
    if "searching" not in was:
        return sound(was, text)
    found = was["searching"]
    return found if isinstance(found, dict) and str(found.get("verdict")) in VERDICTS else None


def wording(item):
    return corpus.digest([item.data.get(key) for key in corpus.STATEMENT_STAMPED])


# @req> REQ-48201419@XQdqCiZAh7Az vsmnvs
def code_digests(uid, tree):
    held, breaks = {}, {}
    for path, numbers in taken(uid, tree.citations, tree.reach).items():
        said = tree.texts[path].split("\n")
        held[path] = [said[number - 1].rstrip("\r") for number in numbers]
        breaks[path] = [at for at in range(1, len(numbers)) if numbers[at] != numbers[at - 1] + 1]
    for path in corpus.mapping(tree.item(uid), corpus.WHOLE_FILES):
        held.setdefault(path, []).append(tree.read(path))
    return {LAYOUT: corpus.digest(breaks), **{
        f"the cited code in `{path}`": corpus.digest(lines) for path, lines in held.items()}}


# @req> REQ-48201419@XQdqCiZAh7Az 5exhui
def corpus_digests(uid, tree):
    own = tree.item(uid)
    stating = {uid, *(corpus.split_address(address)[0] for address in
                      (*corpus.references(own), *corpus.concept_references(own)))}
    stating |= {other for other, text in tree.items.items()
                if uid in text and tree.item(other).get("status") == "approved"
                and corpus.mapping(tree.item(other), "relations").get(uid) == "constrains"}
    return {f"what the corpus states of `{name}`": corpus.digest(
                {key: value for key, value in tree.item(name).items() if key not in UNSTATED})
            for name in stating}


# @req> REQ-48201419@XQdqCiZAh7Az d745aq
def digests_in(root, uid, rests, tree):
    held = {**code_digests(uid, tree), **corpus_digests(uid, tree)}
    for name in rests:
        said = tree.read(Path(os.path.relpath(root / name, root)).as_posix())
        held[f"`{name}`"] = None if said is None else corpus.digest(said)
    return held


def prompt_digests(store, root, uid, text):
    here = Merges(root).here
    return digests_in(root, uid, (), here) if text == prompt(store, root, uid, here) else None


def differing(was, now):
    return sorted(name for name in {**was, **now}
                  if name != LAYOUT and was.get(name) != now.get(name))


# @req> REQ-48201419@XQdqCiZAh7Az kuhrnn
# @req> REQ-42425794@kH6UyKxI05Jq hlgcfd
# @req> REQ-83866154@cMu_MhyJCIu_ a7q46f
def changes_since(merges, was, state):
    given = {**was["digests"], **{f"`{name}`": then for name, then in was["rests"].items()}}
    start = (was.get("carried") or was)["commit"]
    line, committed, brought, merged = {start}, set(), [], False
    for commit, *parents in merges.since(start) if merges.holds("HEAD", start) else []:
        held = [one for one in parents if one in line or merges.holds(start, one)]
        if not held:
            continue
        line.add(commit)
        others = [one for one in parents if one not in held]
        before, now = [state(merges.tree(one)) for one in held], state(merges.tree(commit))
        changed = sorted({name for then in before for name in differing(then, now)})
        if len(parents) != 2 or not merges.mainline.issuperset(others):
            own = [name for name in changed if now.get(name) != given.get(name)]
            if own:
                return f"commit {commit[:7]} changed {', '.join(own)}", brought
            committed.update(changed)
            continue
        sides = merges.remade(*parents)
        if isinstance(sides, str):
            return f"git cannot make the merge {commit[:7]} again to compare it: {sides}", brought
        ours, theirs = map(state, sides)
        if met := differing(ours, theirs):
            return f"the merge {commit[:7]} met a conflict in {', '.join(met)}", brought
        if other := differing(ours, now):
            return (f"the merge {commit[:7]} holds {', '.join(other)} otherwise than git "
                    "merges it"), brought
        if others:
            brought += [(commit, changed)] if changed else []
            merged = merged or bool(changed) or any(
                then[LAYOUT] != now[LAYOUT] for then in before)
    head = cite._git(merges.root, "rev-parse", "HEAD").strip()
    if head not in line:
        return (f"no line of this branch's own commits leads from commit {start[:7]}, "
                "recorded with it, to HEAD"), brought
    uncommitted = {*differing(given, state(merges.tree(start)))} - committed
    at_head, here = state(merges.tree(head)), state(merges.here)
    loose = [name for name in differing(given, here)
             if name in uncommitted or here.get(name) != at_head.get(name)]
    if loose:
        return (f"{', '.join(loose)} stands otherwise than accepted, and no commit since "
                "shows the change"), brought
    return None if merged else ("what it was recorded against changed, and by no merge of "
                                "origin's default branch"), brought


# @req> REQ-48201419@XQdqCiZAh7Az 6e66ym
# @req> REQ-42425794@kH6UyKxI05Jq fkgcil
def carry_fault(store, root, merges, was, now, text):
    if not all(isinstance(was.get(key), kind) for key, kind in (
            ("commit", str), ("wording", str), ("digests", (dict, type(None))),
            ("reading", dict))):
        return ("it was recorded without its commit and the reading accepted, as an earlier "
                "release records it -- record it again")
    item = corpus.find(store, was["uid"])
    if wording(item) != was["wording"]:
        return "the text or acceptance criteria of the item changed"
    if was["digests"] is None:
        return ("what the prompt it was recorded against holds had changed before it was "
                "recorded -- record it again")
    fault, brought = changes_since(merges, was, functools.cache(
        functools.partial(digests_in, root, item.uid, tuple(was["rests"]))))
    if fault:
        return fault
    said = "; ".join(f"the merge {merge[:7]} of origin's default branch changed "
                     f"{', '.join(names)}" for merge, names in brought) or "its prompt changed"
    if not all(isinstance(now.get("head"), str) and merges.holds(now["head"], merge)
               for merge, _ in brought) or text != prompt(store, root, item.uid, merges.here):
        return f"{said}, and {UNREAD}"
    read, gave = last(now, text), was["reading"]
    if read is None or (read["verdict"] == "cannot_tell" and "searching" not in now):
        return f"{said}, and no verdict settles the item since"
    if read["verdict"] != gave.get("verdict"):
        return (f"{said}, and the item is read as {read['verdict'].replace('_', ' ')} now, "
                "where the owner accepted "
                f"{(gave.get('verdict') or 'no verdict').replace('_', ' ')}")
    for one in [one for lines in (gave.get("lines") or [], *gave.get("criteria", []))
                for one in lines]:
        place, line = ("prompt", one) if isinstance(one, str) else (one["file"], one["line"])
        held = text if place == "prompt" else digested(root, place)[0]
        there = {"", *(row.strip() for row in (held or "").split("\n"))}
        if not all(part.strip() in there for part in line.split("\n")):
            return (f"{said}, and a line of the accepted reading does not stand in `{place}`: "
                    f"{line.strip()}")
    return None


# @req> REQ-83866154@cMu_MhyJCIu_ iemvtc
# @req> REQ-20612769@_5z20K3chhuG cvxq6v
def lapse(store, root, merges, was, now, text):
    rests = was.get("rests")
    if not isinstance(rests, dict):
        return "it was recorded without the files it rests on -- record it again"
    fault = carry_fault(store, root, merges, was, now, text)
    if fault is None:
        return None
    gone = [f"`{name}`" for name, then in sorted(rests.items())
            if f"`{name}`" not in fault and digested(root, name)[1] != then]
    return fault + (f"; {', '.join(gone)} changed since it was last recorded" if gone else "")


# @req> REQ-48201419@XQdqCiZAh7Az bbrihz
# @req> REQ-42425794@kH6UyKxI05Jq 35q7tt
# @req> REQ-65477188@mKbEj2Nwoz2i 4xrepe
def acceptances(store, root, merges, held, uid, text):
    at, judged = corpus.digest(text), []
    now = held[at] if isinstance(held.get(at), dict) else {}
    for key, was in held.items():
        if accepted(was) and was.get("uid") == uid:
            direct = was.get("prompt", key) == at and resting(root, was)
            cause = None if direct else lapse(store, root, merges, was, now, text)
            if not (direct or cause):
                carry(root, merges, held, was, at, last(now, text))
            judged.append((was, cause))
    return judged


def carry(root, merges, held, was, at, read):
    was |= {"prompt": at,
            "digests": digests_in(root, was["uid"], (), merges.here),
            "rests": {name: digested(root, name)[1] for name in was["rests"]},
            "carried": {"commit": cite._git(root, "rev-parse", "HEAD").strip(),
                        "issue": read.get("issue")}}
    corpus.atomic_write(root / RECORD, json.dumps(held, indent=1, sort_keys=True) + "\n")


def prompts(store, root, ref):
    touches, here = cite.compare(root, ref)["touches"], Merges(root).here
    return {uid: prompt(store, root, uid, here) for uid in touches}


# @req> REQ-30077988@4xCKpYtAW0_A 7rvm24
# @req> REQ-20612769@_5z20K3chhuG vup552
def unsettled(store, root, ref):
    held, merges = records(root), Merges(root)
    for uid, text in prompts(store, root, ref).items():
        if standing(root, held, text) or filed(root, held, text):
            continue
        causes = [cause for _, cause in acceptances(store, root, merges, held, uid, text)]
        if None in causes:
            continue
        read = sound(held.get(corpus.digest(text)), text)
        yield (f"{uid}: {read['verdict'].replace('_', ' ') if read else 'no verdict'}, and "
               + (f"the owner's acceptance has lapsed: {'; '.join(causes)}" if causes
                  else "no acceptance by the owner that counts")
               + " -- run the pre-pr pass's reading of it, record the owner's acceptance, or "
               "record the issue that holds a fault origin's default branch already holds")


# @req> REQ-23123938@pNzjD3R4wwAe g3ymgd
# @req> REQ-30077988@4xCKpYtAW0_A uowvyt
# @req> REQ-97448674@7nYNwvtD7kYb prhtib
def record(store, root, ref):
    traced = graph.trace(store, root, base=ref)
    behind = [f"behind the corpus, refusing no pass: {graph.outdated(row)}"
              for row in traced["stale"]]
    faults = (["reqctl validate reports a problem -- run it and fix what it names"]
              if validate.run(root) else [])
    faults += [f"reqctl trace --base {ref} reports: {problem}"
               for problem in traced["problems"]]
    faults += unsettled(store, root, ref)
    if faults:
        raise corpus.ReqctlError("\n".join(["no pass record is written:", *faults, *behind]))
    head = cite._git(root, "rev-parse", "HEAD").strip()
    corpus.atomic_write(root / PASS, json.dumps({"commit": head}) + "\n")
    return head, behind
