import functools
import os
from pathlib import Path

from . import baseline, cite, corpus, history
from .reach import Reach

ITEMS = tuple(f"requirements/{folder}/" for folder in corpus.FOLDERS.values())


@functools.cache
def _item(text):
    try:
        data = corpus.loads(text, "an item", aliases=False)
    except corpus.ReqctlError:
        data = None
    return data if isinstance(data, dict) else {"unread": text}


@functools.cache
def _scan(raw):
    return None if b"\0" in raw else raw.decode(errors="ignore").removeprefix(cite.BOM)


@functools.cache
def _cited(path, text):
    return cite.parse([(path, text)])[0]


@functools.cache
def _scanned(root, path):
    return Path(path).suffix in cite.COMMENTS and not any(
        corpus.skipped(root, root / folder) for folder in Path(path).parents[:-1])


# @req> REQ-48201419@XQdqCiZAh7Az s5mxoz
class Tree:
    def __init__(self, merges, blobs):
        self.merges, self.blobs = merges, blobs

    def read(self, path):
        if path not in self.blobs:
            return None
        self.merges.fetch([self.blobs[path]])
        try:
            said = self.merges.raw[self.blobs[path]].decode()
        except UnicodeDecodeError:
            return None
        return said.replace("\r\n", "\n").replace("\r", "\n")

    @functools.cached_property
    def texts(self):
        held = {path: name for path, name in self.blobs.items()
                if _scanned(self.merges.root, path)}
        self.merges.fetch(held.values())
        return {path: text for path, name in held.items()
                if (text := _scan(self.merges.raw[name])) is not None}

    @functools.cached_property
    def citations(self):
        return {held["id"]: held for path, text in self.texts.items()
                for held in _cited(path, text)}

    @functools.cached_property
    def reach(self):
        return Reach(self.texts)

    @functools.cached_property
    def items(self):
        held = {path: name for path, name in self.blobs.items()
                if path.startswith(ITEMS) and path.endswith((".yml", ".yaml"))}
        self.merges.fetch(held.values())
        return {Path(path).stem: self.read(path) or "" for path in held}

    @functools.cached_property
    def named(self):
        return {corpus.name_of(uid, _item(text)): uid for uid, text in self.items.items()
                if corpus.kind_for_uid(uid) in ("parameter", "term", "data")}

    def item(self, name):
        return _item(self.items.get(name) or self.items.get(self.named.get(name), ""))


class Worktree(Tree):
    def read(self, path):
        try:
            return corpus.read_text(self.merges.root / path)
        except corpus.ReqctlError:
            return None

    @functools.cached_property
    def texts(self):
        return {path: text for path, text in cite._sources(self.merges.root)
                if text is not None}

    @functools.cached_property
    def items(self):
        return {path.stem: corpus.read_text(path)
                for path in corpus.item_files(self.merges.root)}


# @req> REQ-48201419@XQdqCiZAh7Az fsrccc
class Merges:
    def __init__(self, root):
        self.root, self.raw = Path(root), {}

    @functools.cached_property
    def here(self):
        return Worktree(self, {})

    @functools.cached_property
    def default(self):
        return baseline._default_ref(self.root)

    @functools.cached_property
    def mainline(self):
        return set(cite._git(self.root, "rev-list", "--first-parent", self.default).split()
                   if self.default else [])

    def since(self, commit):
        apart = [f"^{self.default}"] if self.default else []
        return [row.split() for row in cite._git(
            self.root, "rev-list", "--topo-order", "--reverse", "--parents",
            f"{commit}..HEAD", *apart).splitlines()]

    @functools.cache
    def holds(self, later, commit):
        return not baseline._git(self.root, "merge-base", "--is-ancestor", commit,
                                 later).returncode

    def fetch(self, names):
        if wanted := set(names) - self.raw.keys():
            self.raw |= history.blobs(self.root, wanted)

    @functools.cache
    def tree(self, name):
        rows = (row.partition("\t") for row in os.fsdecode(history._git(
            self.root, "ls-tree", "-r", "-z", name)).split("\0"))
        return Tree(self, {path: meta.split()[2] for meta, _, path in rows
                           if meta.split()[1:2] == ["blob"]})

    @functools.cache
    def remade(self, first, second):
        sides = []
        for favoured, own in (("ours", "2"), ("theirs", "3")):
            done = baseline._git(self.root, "--attr-source", first, "merge-tree", "--write-tree",
                                 "--no-messages", "-z", "-X", favoured, first, second)
            if done.returncode not in (0, 1):
                return done.stderr.strip().partition("\n")[0]
            name, *rows = done.stdout.split("\0")
            blobs = dict(self.tree(name).blobs)
            stages = [(*meta.split(), path) for meta, _, path in
                      (row.partition("\t") for row in rows
                       if row and not row.startswith("160000"))]
            for *_, path in stages:
                blobs.pop(path, None)
            blobs |= {path: blob for _, blob, stage, path in stages if stage == own}
            sides.append(Tree(self, blobs) if stages else self.tree(name))
        return sides
