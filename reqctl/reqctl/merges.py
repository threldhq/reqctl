import functools
from pathlib import Path

from . import baseline, cite, corpus, history
from .reach import Reach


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


# @req> REQ-48201419@XQdqCiZAh7Az fsrccc
class Merges:
    def __init__(self, root):
        self.root, self.raw, self.trees = Path(root), {}, {}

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

    def holds(self, later, commit):
        return not baseline._git(self.root, "merge-base", "--is-ancestor", commit,
                                 later).returncode

    def fetch(self, names):
        wanted, at = sorted(set(names) - self.raw.keys()), 0
        if not wanted:
            return
        out = history._git(self.root, "cat-file", "--batch",
                           given="".join(f"{name}\n" for name in wanted).encode())
        for name in wanted:
            start = out.index(b"\n", at) + 1
            end = start + int(out[at:start].split()[2])
            self.raw[name], at = out[start:end], end + 1

    def tree(self, name):
        if name not in self.trees:
            rows = (row.partition("\t") for row in cite._git(
                self.root, "ls-tree", "-r", "-z", name).split("\0"))
            self.trees[name] = Tree(self, {path: meta.split()[2] for meta, _, path in rows
                                           if meta.split()[1:2] == ["blob"]})
        return self.trees[name]

    def remade(self, first, second):
        if (first, second) not in self.trees:
            self.trees[first, second] = self._remade(first, second)
        return self.trees[first, second]

    def _remade(self, first, second):
        done = baseline._git(self.root, "merge-tree", "--write-tree", "--no-messages",
                             "-z", first, second)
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
