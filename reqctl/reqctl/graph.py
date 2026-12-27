from pathlib import Path

from . import cite, corpus, history, uncited


def unstamped(uid, path):
    return (f"{uid}: {path} cites it without the stamp it was written "
            "against -- cite it again with reqctl tag")


def listing(tree, citations, uid=None):
    named = {(citation["uid"], citation["id"]) for citation in citations}
    # @req> REQ-77594104@x3D--4236Dno 7nucmz
    listed = {str(item.uid): corpus.mapping(item.data, corpus.CITATION_LIST)
              for item in corpus.items(tree)
              if corpus.citable(item)}
    problems = []
    # @req> REQ-13384695@P9NXsZKZp683 3lmvqm
    for owner, held in listed.items():
        if uid and owner != uid:
            continue
        for identity in sorted(i for i in held if (owner, i) not in named):
            problems.append(
                f"{owner}: its citation list holds {identity}, which no "
                f"statement citation names together with {owner} -- "
                f"reqctl unlist {owner} {identity}")
    for citation in citations:
        owner, identity = citation["uid"], citation["id"]
        if (uid and owner != uid) or owner not in listed:
            continue
        # @req+ REQ-67655319@ezp6TxUzJ72E wqruf3
        # @req+ REQ-32191310@aZkvQ6hvIwPv pmll7c
        if identity not in listed[owner]:
            problems.append(
                f"{citation['path']}: citation {identity} of {owner} is not in "
                f"its citation list -- read it against {owner}, then reqctl "
                f"repin {identity}")
        elif listed[owner][identity] != citation["digest"]:
            problems.append(
                f"{citation['path']}: citation {identity} of {owner} covers "
                "lines that changed since its citation list took their digest "
                f"-- read them against {owner}, then reqctl repin {identity}")
        # @req- pmll7c
        # @req- wqruf3
    return problems


# @req> REQ-40478019@_dwqsOpSOQXA bkbrwo
def whole(tree, tags, root=None, uid=None):
    problems = []
    for item in corpus.items(tree):
        owner = str(item.uid)
        if not corpus.citable(item):
            continue
        for path, held in corpus.mapping(item.data, corpus.WHOLE_FILES).items():
            held = held if isinstance(held, dict) else {}
            # @req> REQ-19896380@lvCPXiVYZ6ud lbb72g
            if not corpus.is_test(path):
                tags.setdefault(owner, []).append((path, held.get("pinned") or "", None))
            if root is None or (uid and owner != uid):
                continue
            # @req> REQ-80254000@aV5K4B7jbtHD sb54ru
            if corpus.is_test(path):
                problems.append(f"{path}: the whole-file citation {owner} holds is of "
                                f"a test -- reqctl untag {path} --req {owner}")
                continue
            target = (Path(root) / path).resolve()
            if not target.is_relative_to(Path(root).resolve()):
                # @req> REQ-30898926@Vu28eWaG_1mE plek4e
                problems.append(f"{owner}: it holds a whole-file citation of {path}, "
                                "which is not a file of the code base -- edit "
                                f"{owner}'s whole_file_citations by hand to "
                                f"drop {path}")
                continue
            try:
                text = target.read_bytes().decode()
            except (OSError, UnicodeDecodeError):
                # @req> REQ-30898926@Vu28eWaG_1mE kf3fxw
                problems.append(f"{owner}: it holds a whole-file citation of {path}, "
                                "which does not read -- make the file readable "
                                f"(fix its permissions), or reqctl untag {path} "
                                f"--req {owner}")
                continue
            if held.get("digest") != cite.whole(path, text):
                problems.append(
                    f"{path}: the whole-file citation {owner} holds covers a file "
                    f"that changed since it took its digest -- read it against "
                    f"{owner}, then reqctl tag {path} --req {owner}")
    return problems


def identified(stale, citations):
    named = {}
    for citation in citations:
        named.setdefault((citation["address"], citation["path"],
                          citation["pinned"]), []).append(citation["id"])
    return [{**row, "id": ids.pop() if (ids := named.get(
                (row["uid"], row["path"], row["pinned"]))) else None}
            for row in stale]


# @req> REQ-24608716@rrTjNN2Ay0D0 ivlxhw
def outdated(row):
    remedy = (f"reqctl repin {row['id']}" if row["id"]
              else f"reqctl tag {row['path']} --req {row['uid']}")
    return (f"{row['uid']}: {row['path']} pinned @{row['pinned']}, now "
            f"@{row['held']} -- read it against {row['uid']}, then {remedy}"
            + history.lines(row))


def trace(tree, root, uid=None, base=None, record=False):
    citations, cited_problems = cite.read(root, digested=True, uid=uid)
    # @req> REQ-21635723@CvxpeHCRTgGz qwvqiw
    if record:
        uncited.record(tree, root, citations)
    # @req+ REQ-19896380@lvCPXiVYZ6ud 6rtw6m
    shown = [c for c in citations if not corpus.is_test(c["path"])]
    tags = cite.cited(shown)
    # @req- 6rtw6m
    # @req> REQ-40478019@_dwqsOpSOQXA rvd6f2
    cited_problems += whole(tree, tags, root, uid)
    # @req> REQ-27534660@FbVH2NHsBzRH bc223j
    # @req> REQ-64570886@Zckz3LzHUzXn fv2hvw
    if not uid:
        cited_problems += uncited.problems(tree, root, citations, base)
    # @req> REQ-76962559@NU0P43-PPSGC dyday2
    if uid:
        corpus.find(tree, uid)
    known = {str(item.uid) for item in corpus.items(tree)}
    past = history.History(root)

    rows, problems, unimplemented, stale, deprecated = [], list(cited_problems), [], [], []
    # @req> REQ-19896380@lvCPXiVYZ6ud aes6o5
    # @req> REQ-52825760@f9HMlzmiwhyn 5aendb
    for citation in citations:
        if corpus.is_test(citation["path"]) and (not uid or citation["uid"] == uid):
            problems.append(
                f"{citation['path']}: citation {citation['id']} of "
                f"{citation['uid']} is in a test -- reqctl untag {citation['id']}")
    for item in corpus.items(tree):
        current = str(item.uid)
        # @req> REQ-64570886@Zckz3LzHUzXn jzenja
        if uid and current != uid:
            continue
        data = corpus.raw(item)
        cited = tags.get(current, [])
        files = list(dict.fromkeys(path for path, _, _ in cited))
        rows.append(
            {
                "uid": current,
                "status": data.get("status"),
                "implementation": files,
            }
        )
        if files and not corpus.citable(item):
            # @req> REQ-30898926@Vu28eWaG_1mE 4urczb
            problems.append(
                f"{current}: referenced by {', '.join(files)} -- only a "
                "requirement, a guard, a parameter or a data item is cited "
                f"-- reqctl untag each citation of {current}, then reqctl tag "
                "the requirement stated against it"
            )
        # @req> REQ-35979865@pd7CVJ7isMys iz2v2g
        # @req> REQ-77594104@x3D--4236Dno tizjds
        if (corpus.citable(item)
                and data.get("status") == "deprecated" and cited):
            deprecated += [{"uid": current, "path": path} for path
                           in dict.fromkeys(p for p, pinned, _ in cited if pinned)]
            problems += [unstamped(current, path)
                         for path, pinned, _ in cited if not pinned]
            continue
        if data.get("status") != "approved":
            if files:
                # @req> REQ-30898926@Vu28eWaG_1mE 6ddckc
                problems.append(
                    f"{current}: referenced by {', '.join(files)} but is "
                    f"{data.get('status')}, not approved -- approve it through "
                    f"a corpus pull request, or reqctl untag each citation of "
                    f"{current}"
                )
            continue
        # @req> REQ-77594104@x3D--4236Dno lgfhiu
        if corpus.citable(item):
            for path, pinned, entry in cited:
                # @req+ REQ-74122607@f-RdDZCNkgqC pbsx4y
                address = f"{current}.{entry}" if entry else current
                if entry and entry not in corpus.cited_entries(item):
                    # @req> REQ-30898926@Vu28eWaG_1mE fv4ej6
                    problems.append(
                        f"{address}: referenced by {path} but no such entry -- "
                        f"reqctl untag the citation, or add the entry with "
                        f"reqctl revise {current} --new-entry {entry}")
                    continue
                held = corpus.cited_stamp(item, entry)
                # @req- pbsx4y
                # @req> REQ-75161909@GUQmRsLIBj6Z 7df3my
                if not pinned:
                    problems.append(unstamped(address, path))
                elif pinned != held:
                    # @req> REQ-24608716@rrTjNN2Ay0D0 ofe7e3
                    stale.append({"uid": address, "path": path,
                                  "pinned": pinned, "held": held,
                                  **past.cited(current, data, entry, pinned)})
        # @req> REQ-73027720@2Z15jgYQYfsS 3aqkc5
        if current.startswith(("REQ-", "GUARD-")) and not files:
            unimplemented.append(current)

    if not uid:
        for tagged in sorted(tags):
            if tagged not in known:
                # @req> REQ-30898926@Vu28eWaG_1mE li6jfv
                problems.append(
                    f"{tagged}: referenced by "
                    f"{', '.join(dict.fromkeys(p for p, _, _ in tags[tagged]))}"
                    " but no such requirement -- reqctl untag each citation "
                    f"of {tagged}, or mint it with reqctl new KIND --uid "
                    f"{tagged}"
                )
    # @req> REQ-67655319@ezp6TxUzJ72E eznv3q
    # @req> REQ-13384695@P9NXsZKZp683 qtu6ly
    # @req> REQ-32191310@aZkvQ6hvIwPv 65dur7
    problems += listing(tree, citations, uid)
    # @req> REQ-57367860@Ru8k-xWkVYxO lrbsmk
    # @req> REQ-53246456@QyWuIwzUUElO znto5z
    if base and stale:
        stale = identified(stale, shown)
        held = {row["id"] for row in stale}
        changed = cite.altered(root, base, [c for c in shown if c["id"] in held], partial=True)
        problems += [outdated(row) for row in stale if row["id"] in changed]
        stale = [row for row in stale if row["id"] not in changed]

    return {"rows": rows, "problems": problems, "stale": stale,
            "deprecated": deprecated, "unimplemented": sorted(unimplemented),
            "citations": [c for c in shown if not uid or c["uid"] == uid]}
