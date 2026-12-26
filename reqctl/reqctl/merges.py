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
        return {}
    return data if isinstance(data, dict) else {}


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

    def item(self, uid):
        return _item(self.items.get(uid, ""))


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
        done = baseline._git(self.root, "merge-tree", "--write-tree", "--no-messages", "-z",
                             first, second)
        if done.returncode not in (0, 1):
            return None
        name, *rows = done.stdout.split("\0")
        made, stages = self.tree(name), {}
        for meta, _, path in (row.partition("\t") for row in rows if row):
            _, blob, stage = meta.split()
            stages.setdefault(path, {})[stage] = blob
        if not stages:
            return made, made
        ours, theirs = dict(made.blobs), dict(made.blobs)
        for path, staged in stages.items():
            said = made.read(path) or ""
            marked = corpus.CONFLICTED.search(said)
            for side, stage, text in zip((ours, theirs), "23", corpus.sides(said)):
                if marked:
                    side[path] = corpus.digest(text)
                    self.raw[side[path]] = text.encode()
                elif stage in staged:
                    side[path] = staged[stage]
                else:
                    side.pop(path, None)
        return Tree(self, ours), Tree(self, theirs)
