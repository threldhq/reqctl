#!/usr/bin/env python3

import base64
import contextlib
import difflib
import fnmatch
import functools
import hashlib
import itertools
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
import unicodedata
from collections import Counter
from pathlib import Path
from urllib.parse import unquote, urlsplit

ITEM_FOLDERS = {"reqs": "REQ", "guards": "GUARD", "params": "PARAM",
                "terms": "TERM", "data": "DATA"}
_ITEMS = "|".join(ITEM_FOLDERS)
_UIDS = "|".join(ITEM_FOLDERS.values())
_CORPUS = f"{_ITEMS}|baselines"
_ROOT = r"(?<![\w.-])requirements"
_BASELINE_FILE = rf"{_ROOT}/baseline\.ya?ml"

ITEM = re.compile(rf"{_ROOT}/({_ITEMS})/({_UIDS})-\d{{8}}\.ya?ml$")
BASELINE = re.compile(rf"{_ROOT}/baselines/|{_BASELINE_FILE}")
# @req> REQ-22704490@u7IClIQOfStA yn3jbh
CORPUS_DIR = re.compile(
    rf"{_ROOT}/({_CORPUS})(?![\w.-])"
    rf"|{_BASELINE_FILE}"
    rf"|{_ROOT}" r"/[^/\s]*[*?{\[$`]"
    r"|\bcd\s+requirements(?![\w.-])"
)
CORPUS_ROOT_NAME = "requirements"
# @req+ REQ-22704490@u7IClIQOfStA 7yczev
SCHEMAS_CALL = re.compile(r"\s*cd\s+requirements/schemas(?:\s*(?:&&|;)\s*[A-Za-z][\w-]*(?:\s+-[\w-]+)*)*\s*")
# @req- 7yczev
CORPUS_FOLDERS = (*ITEM_FOLDERS, "baselines")
CORPUS_FILE = re.compile(rf"{_ROOT}/(?:({_ITEMS})/({_UIDS})-\d{{8}}|baselines/BASELINE-[^/]*)\.ya?ml$")
REDIRECT = re.compile(rf">[>|]?&?\s*[^\s>]*({_ROOT}/({_CORPUS})|{_BASELINE_FILE})")
REDIRECT_TARGET = re.compile(r">[>|]?&?[ \t]*((?:\$\((?:[^()]|\([^()]*\))*\)|`[^`]*`|[^\s<>;&|()`])+)")
REDUNDANT = re.compile(r"/(?:\./)+|//+")
PARENT = re.compile(r"(^|/)(?!\.\./)[^/\s]+/\.\./")
PATH_KEY = re.compile(
    r"(^|_|[a-z])(path|paths|pathname|file|files|filename|filenames|dest"
    r"|destination|dir|directory|folder|folders|target|output|src|dst|source"
    r"|to|uri)$", re.IGNORECASE)
PATH_SHAPE = re.compile(r"[^\s'\"`$();|<>]+")
FILE_URL = re.compile(r"file:[/\\]+\S*", re.IGNORECASE)
AGENT_READS = ("Read", "Grep", "Glob")
AGENT_WRITES = ("Write", "Edit", "MultiEdit", "NotebookEdit")
READS_NO_URL = AGENT_READS + AGENT_WRITES
COMMAND_KEY = re.compile(r"(^|_|[a-z])(command|cmd|script|shell)$", re.IGNORECASE)
GLOB_KEY = re.compile(r"(^|_|[a-z])pattern$", re.IGNORECASE)
GREP_GLOB_KEY = re.compile(r"^glob$")
BRACE = re.compile(r"\{([^{},]*,[^{}]*)\}")
SEQUENCE = re.compile(r"\{(?=[^{}]*\})[^{}]*\.\.")
SETTER = re.compile(r"^(export|declare|typeset|local|read(only|array)?|mapfile|getopts"
                    r"|let)$|\$\{\w+(\[[^]]*\])?:?=")
UNQUOTED_WORD = re.compile(r"[\w@%+=:,./{}-]+")
PARAMETER = re.compile(r"\$\{[^{}]*\}")
EXPANSION = re.compile(r"\$(?:\{[^{}]*\}|\((?:[^()]|\([^()]*\))*\)|\w+|[@*#?$!-])|`[^`]*`")
ANSI_C = re.compile(r"\\.|(\$*)('_*')")
SED_PLAIN = re.compile(r"'(?:(?:(?:\d+|\$|/(?:\\[^']|[^/\\'])*/)(?:,(?:\d+|\$|/(?:\\[^']|[^/\\'])*/))?)?"
                       r"!?[pdlnNPDq=](?:;|(?=')))+'")
SED_WRITE = re.compile(r"(?=[wW][ \t]*([^\n]{1,4096}))")
SED_SHORT = {**dict.fromkeys("bsnrzuE", ""), "e": "e", "f": "f", "l": "l", "i": "i"}
SED_LONG = {**dict.fromkeys(("binary", "debug", "follow-symlinks", "help", "null-data", "posix", "quiet",
                             "regexp-extended", "sandbox", "separate", "silent", "unbuffered",
                             "version", "zero-terminated"), ""),
            "expression": "e", "file": "f", "line-length": "l", "in-place": "i"}
SED_SKIP = re.compile(r"[\s;]*")
SED_BLANK = re.compile(r"[ \t]*")
SED_NOT = re.compile(r"[ \t]*(?:![ \t]*)*")
SED_NUMBER = re.compile(r"\d+(?:~\d+)?|\$|[+~]\d+")
SED_REGEX_FLAGS = re.compile(r"[IM]*")
SED_FLAGS = re.compile(r"(?:[ \t]*[gpIiMme\d])*")
SED_WORD = re.compile(r"[ \t]*[^\s;]*")
SED_COUNT = re.compile(r"[ \t]*\d*")
ANSI_ESCAPE = re.compile(
    r"\\(?:([0-7]{1,3})|x([0-9A-Fa-f]{1,2})|u([0-9A-Fa-f]{1,4})|U([0-9A-Fa-f]{1,8}))|\\.")
STDIN_ARGUMENTS = re.compile(r"\bxargs\b|--pathspec-f")
# @req> REQ-75038049@zv2WExRPUXOy qhx42t
WRAPPERS = ("env", "command", "nohup", "sudo", "doas", "timeout", "nice", "time",
            "exec", "xargs", "stdbuf", "builtin", "setsid", "ionice", "busybox")
REDIRECTION = re.compile(r"\d*(?:<<<|<>|>\||>>|<<|<|>)")
SHELLS = ("sh", "bash", "dash", "zsh", "ksh", "csh", "tcsh")
ECHO_FLAGS = re.compile(r"-[neE]+")
ECHO_ESCAPE = re.compile(r"\\(?:0([0-7]{0,3})|x([0-9A-Fa-f]{1,2})|u([0-9A-Fa-f]{1,4})|U([0-9A-Fa-f]{1,8})"
                         r"|c.*|[abeEfnrtv\\])", re.DOTALL)
FIND_RUNS = ("-exec", "-execdir", "-ok", "-okdir")
# @req+ REQ-22704490@u7IClIQOfStA bvbzju
FIND_READS = (
    "-H", "-L", "-P", "-not", "-a", "-and", "-o", "-or", "-daystart", "-follow", "-nowarn", "-regextype",
    "-warn", "-depth", "-maxdepth", "-mindepth", "-mount", "-noleaf", "-xdev", "-ignore_readdir_race",
    "-noignore_readdir_race", "-amin", "-anewer", "-atime", "-cmin", "-cnewer", "-context", "-ctime",
    "-empty", "-false", "-fstype", "-gid", "-group", "-ilname", "-iname", "-inum", "-iwholename",
    "-iregex", "-links", "-lname", "-mmin", "-mtime", "-name", "-newer", "-nouser", "-nogroup", "-path",
    "-perm", "-regex", "-readable", "-writable", "-executable", "-wholename", "-size", "-true", "-type",
    "-uid", "-used", "-user", "-xtype", "-print0", "-printf", "-print", "-ls", "-prune", "-quit")
FIND_ALONE = re.compile(
    r"""[ \t\n]*find(?:[ \t]+(?:[A-Za-z0-9_./:,@%+-]|'[ -&(-~]*'|"[ #%-\[\]-_a-~]*")+)*(?:[ \t]+2>/dev/null)?[ \t\n]*""")
# @req- bvbzju
CHDIR = re.compile(r"--c.*|-[^-]*[CD].*")
FUNCTION = re.compile(r"(?:function\s+)?([^\s()]+)\s*\(\s*\)|function\s+(\S+)")
READ_OPTIONS = ("-C", "--git-dir", "--work-tree", "-c")
READ_FLAGS = ("--literal-pathspecs", "--glob-pathspecs", "--noglob-pathspecs", "--icase-pathspecs")
GIT_VALUED = (*READ_OPTIONS, "--namespace", "--config-env")
READ_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_LITERAL_PATHSPECS",
            "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_ICASE_PATHSPECS")
COMMAND_CONFIG = ("GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")
CONFIG_HOMES = ("HOME", "XDG_CONFIG_HOME", "GIT_CONFIG", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM")
TRUSTED_SCOPES = ("system", "global")
CORPUS_ENTRIES = (*ITEM_FOLDERS, "baselines", "baseline.yml", "baseline.yaml")
GLOB_LIMIT = 4096
YAML_TYPES = ("yaml", "crystal", "dockercompose", "all")
CWD_LIMIT = 64
DEADLINE = time.monotonic() + 30
JUDGED = ("git", "rm", "patch", "find", "eval", *SHELLS)
DASHED_GIT = re.compile(r"git-[A-Za-z0-9][\w-]*")
BASH_SEQUENCE = re.compile(r"\{(?:[+-]?\d+\.\.[+-]?\d+|[A-Za-z]\.\.[A-Za-z])(?:\.\.[+-]?\d+)?\}")
# @req> REQ-36282702@AWulwIzGtu9G 5ioead
LONG_FLAGS = ("--force", "--hard", "--merge", "--discard-changes", "--dry-run", "--staged",
              "--worktree", "--interactive", "--patch")
NO_COMMIT = {"merge": ("--ff-only", "--no-commit", "--squash", "--abort", "--quit"),
             "cherry-pick": ("-n", "--no-commit", "--abort", "--quit", "--skip"),
             "revert": ("-n", "--no-commit", "--abort", "--quit", "--skip"),
             "pull": ("--ff-only", "--dry-run"),
             "rebase": ("--abort", "--quit", "--edit-todo", "--show-current-patch")}
READ_VERBS = ("cat", "head", "tail", "less", "more", "nl", "wc", "ls", "stat",
              "file", "grep", "rg", "diff", "cut", "jq", "reqctl", "echo", "printf",
              "cmp", "sha1sum", "sha256sum", "sha512sum", "md5sum", "cksum", "du",
              "tree", "realpath", "basename", "dirname", "column", "test")
NAME_ONLY = ("ls", "stat", "file", "reqctl", "echo", "printf", "du", "tree",
             "realpath", "basename", "dirname", "test")
READ = re.compile(rf"^\s*({'|'.join(READ_VERBS)})(?=\s|$)")
CONTENT_READ = re.compile(
    rf"^\s*({'|'.join(v for v in READ_VERBS if v not in NAME_ONLY)})(?=\s|$)")
TEST = re.compile(r"\s*(?:(?:if|elif|while|until|then|do|else|time|[!{])\s+)*(?:test|\[\[?)(?!\S)")
SINK = re.compile(
    r"^\s*(sort|uniq|awk|sed|tr|tac|rev|xxd|od|paste|fold|fmt)(?=\s|$)"
)
SINK_WRITES = re.compile(r"(?:^|\s)-(?:i|o|w)\b|--in-place|--output|>")
LISTS_FILES = ("--files0-from", "--files-from", "--fromfile")
AWK_RUNS = re.compile(r"getline|system|[|@]")
AWK_PROGRAM_FILE = ("-f", "-E", "-i", "-l", "--f", "--e", "--i", "--l")
SED_QUIET = re.compile(r"-[nErusz]+|--(?:quiet|silent|regexp-extended|posix|null-data"
                       r"|unbuffered|separate)")
_SED_ADDRESS = r"(?:\d+|\$|/(?:\\.|[^/\\\n])*/I?)"
SED_SCRIPT = re.compile(
    rf"(?:\s*(?:{_SED_ADDRESS}(?:,{_SED_ADDRESS})?!?\s*)?"
    r"(?:s(?P<d>[^\\\n\w\s])(?:\\.|(?!(?P=d))[^\\\n])*(?P=d)"
    r"(?:\\.|(?!(?P=d))[^\\\n])*(?P=d)[gpIiMm0-9]*|[pdqP=])\s*(?:;|$))+")
# @req+ REQ-38099593@mJ9vnM77-RdT 2x3zhi
SEARCHES = ("grep", "egrep", "fgrep", "rg", "ag")
RUNS_PROGRAM = ("--open-files-in-pager", "--pre", "--pager", "--hostname-bin")
OPENS_PAGER = re.compile(r"-[0-9A-Za-z]*O")
QUIET_REDIRECT = re.compile(
    r"[0-9]?>(?:&[ \t]*(?:[12]|-)|>?[ \t]*/dev/null)(?=[ \t\n|&;()<>]|$)")
WRITES_NOTHING = tuple(verb for verb in READ_VERBS
                       if verb not in ("less", "more", "file", "tree")) + (
    "tr", "tac", "rev", "od", "paste", "fold", "fmt", "cd")
SORT_WRITES = re.compile(r"-[A-Za-z]*o|--o|--co")
OPENER = "@req"
SPLITS = "$`{}%?*+|"
SIGNS = "+>-"
WILDCARD = frozenset(OPENER + OPENER.upper() + SIGNS)
PATTERN_ESCAPE = re.compile(r"\\(?:x\{([0-9A-Fa-f]+)\}|x([0-9A-Fa-f]{1,2})|u([0-9A-Fa-f]{4})|U([0-9A-Fa-f]{8})"
                            r"|o([0-7]{1,3})|d([0-9]{3})|([0-7]{1,3})|([pP](?:\{[^{}]*\}|[A-Za-z])|[A-Za-z])|(.))",
                            re.DOTALL)
ESCAPE_BASES = (16, 16, 16, 16, 8, 10, 8)
ESCAPE_CLASSES = {"w": frozenset(OPENER[1:] + OPENER[1:].upper()), "p": WILDCARD}
PATTERN_BRACKET = re.compile(r"\[([\^!]?)(\]?(?:\[([:=.])[^\]]{1,32}?\3\]|[^\]])*)\]")
PATTERN_CLASS = re.compile(r"\[([:=.])([^\]]{1,32}?)\1\]")
QUANTIFIER = re.compile(r"\\?[?*{]")
GROUPING = re.compile(r"\(\?:|\\[QE]|[()'\"]")
CITED_NAMES = re.compile(r"@req[+>-][ \t]+(?:[^\s@]+@([\w-]+)[ \t]+)?([\w-]+)")
NAME = re.compile(r"[\w-]+")
# @req> guard_input_limit@v87jyIhQeygI vjlbgl
INPUT_LIMIT = 20_000
# @req- 2x3zhi
# @req> git_read_forms@5d0_Etfuv7Lx r2wro4
# @req> REQ-87066486@AtzPEAcAbJ1v jotjhc
GIT_READ = re.compile(
    r"^\s*git([ \t]+(-C[ \t]+[\w./~-]+|-[Pp]|--no-pager|--paginate))*"
    r"[ \t]+(?:(?P<read>log|show|diff|status|blame|ls-files)|add|commit)(?=[ \t\n]|$)"
)
ASSIGNED_NAME = re.compile(
    r"\s*(?:\w+(?:\[[^\]]*\])?\+?=[^\s<>&|;()]*\s+)*(?:(?:declare|local|typeset|export|readonly)\s+(?:-\S+\s+)*)?\w+")
HEREDOC = re.compile(r"(?<!<)<<(?!<)(-?)[ \t]*")
AMP_REDIRECT = re.compile(r"[0-9]?>&[ \t]*[0-9]*|&>>?")
SUBSHELL = re.compile(r"\$\(|`|<\(|>\(")
_WORD = r"""(?:\\.|'[^']*'|"(?:\\.|[^"\\])*"|\$\((?:[^()]|\([^()]*\))*\)|`[^`]*`|[^\s()\\'"`;&<>])"""
COMPOUND = re.compile(
    r"(?:\s*(?:(?:if|then|elif|else|while|until|do|in|time(?:\s+-p)?|coproc(?:\s+\w+(?=\s*[({]))?)"
    r"(?![^\s(])|[!{](?!\S)|(?:for|select)\s+\w+|(?:for\s*)?\(\((?:[^()]|\([^()]*\))*\)\)"
    rf"|case\s+{_WORD}+\s+in(?!\S)|(?:function\s+)?[^\s()]+\s*\(\s*\)|function\s+\S+"
    rf"|\(?\s*{_WORD}*(?:\s*\|\s*{_WORD}*)*\s*\)))*")
CASE = re.compile(rf"(?<![^\s;&|(])(?:case(?=\s+{_WORD}+[\s;]+in(?![^\s;&|)]))|esac(?![^\s;&|)]))")
QUOTED_TO = {"'": re.compile("[^']*'"), "$'": re.compile(r"(?:\\.|[^\\'])*'", re.DOTALL),
             '"': re.compile(r'(?:\\.|[^"\\])*"', re.DOTALL)}
TICKED = re.compile(r"(?:\\.|[^\\`])*`", re.DOTALL)
OUTPUT_FLAG = re.compile(r"--output\b|--in-place\b")
SORT_OUTPUT = re.compile(r"-[A-Za-z]*o|--o")
READ_OUTPUT = re.compile(r"^\s*(?:tree\s(?:.*\s)?-[A-Za-z]*o|less\s(?:.*\s)?(?:-[A-Za-z]*[oO]|--(?:log|LOG)-[fF])"
                         r"|file\s(?:.*\s)?(?:-[A-Za-z]*C|--compile))")
PUSH_LONG_DESTRUCTIVE = ("--force", "--force-with-lease", "--force-if-includes",
                         "--mirror", "--delete", "--prune")
GLUED_OPTION = re.compile(r"^-+[A-Za-z0-9]*?(?=requirements)")
ESCAPE = re.compile(r"\\(?=[A-Za-z0-9/])")
QUOTED_REDIRECT = re.compile(r"""(>[>|]?\s*)(['"])([^'"]*)\2""")
GLOB_CHAR = re.compile(r"[*?\[\]{}]")
BRACKET = re.compile(r"\[!?\]?(?:\[([:=.]).+?\1\]|[^\]])*\]")
POSIX_CLASS = re.compile(r"\[([:=.])(.+?)\1\]")
CLASSES = {"alnum": str.isalnum, "alpha": str.isalpha, "ascii": str.isascii,
           "blank": lambda char: char == "\t" or unicodedata.category(char) == "Zs",
           "cntrl": lambda char: unicodedata.category(char) == "Cc", "digit": str.isdigit,
           "graph": lambda char: char.isprintable() and not char.isspace(),
           "lower": str.islower, "print": str.isprintable,
           "punct": lambda char: char.isprintable() and not char.isalnum() and not char.isspace(),
           "space": str.isspace, "upper": str.isupper,
           "word": lambda char: char.isalnum() or char == "_",
           "xdigit": lambda char: char in "0123456789abcdefABCDEF"}
LITERAL_CHAR = re.compile(r"[^*?\[\]{}]")

UNQUOTED = str.maketrans("", "", "'\"\\")
CITATION_LINE = re.compile(r"^\s*(?:(?:#+|<!--|//|--)\s*)?@req[+>-](?:\s|$)")

# @req+ REQ-51296881@8h-e1bOYkZtT etn3fq
# @req+ REQ-67599992@TMfnHY-C4hOv jzjikg
UNREADABLE = (
    "The requirements guard could not read {what}, so it cannot judge this "
    "tool call.\n"
    "Denying rather than allowing: an unreadable call is the one case where the "
    "guard knows it is blind, and a blind guard that waves the call through is "
    "no guard. Tell the owner if this repeats."
)

FILTER_SCRIPTED = (
    "git filter-branch {flag} runs its argument as a shell command -- rewrite "
    "history without a filter option that runs a command, or ask the owner to "
    "run it"
)

NOT_UTF8 = "{file} is not valid UTF-8 -- save it as UTF-8, then retry the edit"

USE_REQCTL = (
    "Requirements are reached through reqctl, never by editing files.\n"
    "  reqctl new requirement | reqctl context UID\n"
    "  reqctl validate | reqctl trace\n"
    "Approval and baselining are the owner's, on a pull request."
)

NOT_A_KNOWN_READ = (
    "Shell command reaching the requirements corpus outside the known-safe "
    "forms blocked: {target}\n" + USE_REQCTL
)

DIRECT_READ = (
    "Direct read of the requirements corpus blocked: {target}\n"
    "Read it through reqctl instead: `reqctl context UID`, `reqctl export`."
)

SEARCHES_CORPUS = (
    "Grep over {base} blocked: it searches the requirements corpus at {root}.\n"
    "Give Grep a path that does not hold the corpus, or a glob or type that matches no "
    "corpus file, such as the glob !requirements.\n"
    "Read the corpus through reqctl: `reqctl context UID`, `reqctl export`."
)

SEARCHES_TREE = (
    "{target} blocked: it searches the requirements corpus at {root}.\n"
    "Search folders that do not hold the corpus{exclusion}.\n"
    "Read the corpus through reqctl: `reqctl context UID`, `reqctl export`."
)

ON_DEFAULT = (
    "Commit on the default branch {branch} blocked.\n"
    "  git checkout -b claude/<name>\n"
    "{branch} is what the owner merges into, never what an agent commits to."
)

LEVEL_WITH_DEFAULT = "\n  git merge --ff-only origin/{branch} brings it level without a commit."

NO_DEFAULT = (
    "Commit blocked: origin names no default branch, so the guard cannot tell "
    "whether this commit lands on it.\n"
    "  git remote set-head origin --auto"
)

MOVES_DEFAULT = (
    "{what} blocked: it points the default branch {branch} at a commit "
    "origin/{branch} does not reach, or at one that does not descend from where "
    "{branch} stands.\n"
    "  git merge --ff-only origin/{branch} brings it level with origin\n"
    "Work that is not on origin belongs on its own branch: git checkout -b claude/<name>"
)

UNNAMED_DEFAULT = (
    "{what} blocked: origin names no default branch, so the guard cannot tell "
    "whether this moves it.\n"
    "  git remote set-head origin --auto"
)

DISCARDS_WORK = (
    "This discards uncommitted work:\n"
    "{listing}\n"
    "Commit it first, then run the command -- or ask the owner."
)

DELETES_STASH = (
    "This deletes stashed work that the commit HEAD names does not hold:\n"
    "{listing}\n"
    "Bring it back with git stash branch NAME or git stash pop, then commit it -- or ask the owner."
)

INTO_SUBMODULES = (
    "Discard into submodules through {source} blocked: the guard does not read inside "
    "submodules.\n"
    "Add --no-recurse-submodules, then run the command in each submodule with git -C."
)

UNKNOWN_GIT = (
    "git {subcommand} blocked: the guard finds no git command or alias of that name, so it "
    "cannot judge what runs.\n"
    "Spell the git command in full."
)

HAND_CITATION = (
    "A statement citation is written only by reqctl.\n"
    "  reqctl tag PATH --from N --to M --req UID | reqctl repin ID | reqctl untag ID"
)

NOT_A_READ = (
    "{tool} in a command naming a statement citation blocked: such a command may "
    "only read.\n"
    "Search with grep, rg or git grep, piped only to reads such as head, cut, sort, "
    f"uniq or wc.\n{HAND_CITATION}"
)

LONG_INPUT = (
    "{key} of {length} characters blocked: the guard reads a path, command or "
    f"pattern of at most {INPUT_LIMIT} characters.\n"
    "Write a longer script to a file with the Write tool and run the file, name "
    "the path without redundant segments, or search with a shorter pattern."
)

UNREAD_COMMAND = (
    "{found} in a command naming a statement citation blocked: the guard reads "
    "such a command only on one line, with no backslash, $ or backtick outside "
    "single quotes and no unquoted brace, parenthesis or <.\n"
    "Put its pattern and options in single quotes, on one line, and name files "
    "as operands."
)

INEXACT = (
    "old_string is not in {target} exactly as written, and the file or new_string holds "
    "a statement citation.\n"
    "Give old_string exactly as the file holds it, quotes and escapes included."
)
# @req- etn3fq
# @req- jzjikg

# @req+ REQ-51296881@8h-e1bOYkZtT wojed2
TELL_OWNER = "Tell the owner if this repeats."
UNWRITTEN_SCRIPT = UNREADABLE.replace(TELL_OWNER, "Write the script in a call of its own, then run it.")
UNSPELLED_RUN = UNREADABLE.replace(TELL_OWNER, "Spell each run out, naming the file it runs outright.")
UNMADE_FOLDER = UNREADABLE.replace(TELL_OWNER, "Clone or create the folder in a call of its own first.")
# @req- wojed2

WHOLE_TREE: list[str] = []
FORCE = ("-f", "--force", "--discard-changes")
# @req+ worktree_commands@PiGBxgdsSWQd idsfal
# @req+ REQ-87066486@AtzPEAcAbJ1v bputo3
RESTORES = ("checkout", "restore", "reset", "clean", "switch")
LOSES = ("checkout-index", "mv", "read-tree", "reflog", "rm", "stash", "update-ref", "worktree")
# @req- bputo3
# @req- idsfal
JUDGED_GIT = ("push", "commit", "apply", "am", "remote", "symbolic-ref", "update-ref", "fetch",
              "branch", *NO_COMMIT, *RESTORES)
UNTRACKED = ("??", "!!")
UNTRACKED_ONLY = ("??",)
# @req> REQ-36282702@AWulwIzGtu9G gupdwd
IGNORED_ONLY = ("!!",)

# @req+ REQ-30013664@ijHTWP75cTcK rmhljp
WRITES_DEFAULT = (
    "{what} blocked: it writes to {branch}, the default branch of origin.\n"
    "  git push -u origin claude/<name>, then open a pull request into {branch}\n"
    "Only merging a pull request writes to {branch}."
)

UNRESOLVED_WRITE = (
    "{what} blocked: the guard cannot tell which branch of origin it writes to, or "
    "origin names no default branch.\n"
    "Name the branch outright, or run `git remote set-head origin --auto`."
)
# @req- rmhljp

# @req> origin_query_seconds@QD8PvG3tkf2s lm2l7z
# @req> REQ-87066486@AtzPEAcAbJ1v r5qzgs
ORIGIN_QUERY_SECONDS = 10

# @req> REQ-14590906@7HafgqX9CF9- 7r3vt3
ORIGIN_SILENT = (
    "{what} blocked: origin did not report its default branch: `git ls-remote --symref "
    f"origin HEAD` failed, named no default branch, or took over {ORIGIN_QUERY_SECONDS} "
    "seconds.\n"
    "Run it to see why, fix origin or the connection, then retry."
)

# @req> elucidate_agents@n9BNBtOe7I6g tu4atx
ELUCIDATE_AGENTS = ("best_in_class", "coverage", "judge", "recall")
# @req> boundary_check_seconds@s8QJiqN1sFA5 jayff3
BOUNDARY_CHECK_SECONDS = 10
OUTSIDE_MANIFESTS = (
    "{tool} of {target} by {agent} blocked: no spawn manifest under "
    ".elucidate/<run>/workflow/ states it as the {role} path of a {agent} agent.\n"
    "{remedy}"
)
WRITE_REMEDY = "Write the return to the path your prompt names, and nothing else."
UNNAMED_AGENT_PATH = (
    "{tool} by {agent} blocked: it names no path, so it cannot be judged against "
    "the spawn manifests.\nName the file your prompt names."
)
AGENT_TOOL = (
    "{tool} by {agent} blocked: an elucidate agent's writes can be judged against "
    "the spawn manifests only through the file tools, and {tool} is not one.\n" + WRITE_REMEDY
)
BOUNDARY_LATE = (
    "Elucidate agent's call blocked: judging it against the spawn manifests took over "
    f"{BOUNDARY_CHECK_SECONDS} seconds.\n"
    "Retry the call; if it repeats, remove the .elucidate folders of finished runs."
)

# @req+ REQ-75564975@kR-BIGM3krAM sjmzez
MOVES_ORIGIN_HEAD = (
    "{what} blocked: it changes or deletes the local origin/HEAD other than by "
    "setting it to origin's default branch.\n"
    "  git remote set-head origin --auto"
)
ORIGIN_HEAD_FILE = re.compile(r"(?<![\w.-])(?:refs/+remotes/+origin/+HEAD|packed-refs)(?![\w.-])")
# @req- sjmzez

MOVES_ORIGIN_REF = (
    "{what} blocked: it writes a remote-tracking ref of origin other than by fetching from "
    "origin, pushing to origin, or setting origin/HEAD to origin's default branch.\n"
    "  git fetch origin"
)
ORIGIN_REF_FILE = re.compile(
    r"(?<![\w.-])refs/+remotes(?:/*(?=$|[\s'\";|&)<>])|/+origin(?![\w.-])|/+[^\s/]*[*?[])")
LEADING = re.compile(r"(?:\s*(?:\((?=[^;&|()]*\)\s*$)|(?:LANG|LANGUAGE|LC_[A-Z]+)=\S*\s"
                     rf"|(?:timeout\s+\d[\d.]*[smhd]?|{'|'.join(WRAPPERS)})\s))*")
PLAIN = re.compile(r"(?:[\w \t\n.,:/=+%@!{}();|&\"'\[\]-]|\$(?:[A-Za-z_]|\{[A-Za-z_]\w*\}))*")
UNRESOLVED_REMOTE = (
    "{what} blocked: neither its text nor the repository's git configuration determines "
    "the remote it fetches from.\nName the remote outright."
)
FETCH_VALUED = ("--depth", "--deepen", "--shallow-since", "--shallow-exclude", "--refmap", "-o",
                "--push-option", "--recurse-submodules", "--repo", "-j", "--jobs",
                "--upload-pack", "--negotiation-tip", "--server-option", "--filter",
                "--submodule-prefix", "--recurse-submodules-default", "--receive-pack", "--exec")
SUBMODULE_FLAGS = ("--recurse-submodules", "--no-recurse-submodules")
MERGE_VALUED = ("-m", "-s", "--strategy", "-X", "--strategy-option", "-F", "--file",
                "--into-name", "--cleanup", "--depth", "--deepen", "--shallow-since",
                "--shallow-exclude", "--upload-pack", "-o", "--server-option",
                "--negotiation-tip", "--refmap")

# @req> REQ-75038049@zv2WExRPUXOy g3ql3s
# @req> REQ-51296881@8h-e1bOYkZtT eifscp
UNHELD_SCRIPT = (
    "Running {file} blocked: it names the requirements corpus ({found}), and the "
    "default branch of origin does not hold it unchanged at its path.\n"
    "Run it from a clone outside the project's working tree: change directory into the "
    "clone in the same command, then run the file.\n" + USE_REQCTL
)
OUTSIDE_SCRIPT = (
    "Running {file} blocked: it names the requirements corpus ({found}), and it would run "
    "with its working directory inside the project's working tree, or in one the guard "
    "cannot resolve.\nRun it from outside that working tree: change directory to a folder "
    "outside it in the same command, then run the file."
)
ABSOLUTE_SCRIPT = (
    "Running {file} blocked: it names the requirements corpus by an absolute path inside "
    "the project's working tree ({found}).\n" + USE_REQCTL
)

# @req+ REQ-75038049@zv2WExRPUXOy kbbyh4
PLUGIN_ROOT = Path(__file__).resolve().parent.parent
FINGERPRINTS = frozenset({
    "2037076c010393230e2059a68b1e266143ec21d2001f2a5893e9a095bd47b475",
    "84fd4303509617b24dfbfc416c0456b5ca5e56bf937b016d54379c66dc77f0a8",
    "314ecfb71cd651898fc83d6a2f64e3ec08b3089eb82ea58367dfd5bc7c8acbdd",
})
# @req- kbbyh4
PLUGIN_SPELLINGS = {str(PLUGIN_ROOT), os.path.abspath(Path(__file__).parent.parent)}
# @req> REQ-59919160@eEBU6tuB77Dq xae2nk
PLUGIN_WRITE = (
    "Changing the reqctl plugin's own folder blocked: {target}\n"
    "The plugin changes through a reqctl release: edit its sources in the reqctl "
    "repository, then `claude plugin update reqctl@reqctl`."
)
SED_UNJUDGED = (
    "{what} blocked: the guard cannot tell what its sed script runs, because {why}.\n"
    "Run the command itself, or give sed an inline script whose e commands spell out their command "
    "with no backslash, and no e flag on s."
)
# @req> REQ-59919160@eEBU6tuB77Dq z3p2ti
PLUGIN_UNRESOLVED = (
    "{target} blocked: the guard cannot tell where it writes, so it cannot rule out the reqctl "
    "plugin's own folder.\n"
    "Spell the path out, with no variable, substitution, glob or unresolved cd before it. The "
    "plugin itself changes through a reqctl release: edit its sources in the reqctl repository, "
    "then `claude plugin update reqctl@reqctl`."
)
PLUGIN_SCRIPT = (
    "Running {file} blocked: it names the reqctl plugin's own folder, and the default branch "
    "of origin does not hold it unchanged at its path.\n"
    "The plugin changes through a reqctl release: edit its sources in the reqctl repository, "
    "then `claude plugin update reqctl@reqctl`."
)
WRITTEN_SCRIPT = (
    "Running {file} blocked: the text this call writes into it names {found}.\n"
    "Reach the requirements corpus through reqctl, and change the plugin through a reqctl "
    "release; a script that names neither runs as written."
)
RUNTIME_ARGUMENT = (
    "{name} blocked: the guard cannot tell what the shell function {name} runs, because its "
    "argument {word} is built at run time.\n"
    "Run the command directly, or spell the function's arguments out."
)
FUNCTION_BODY = re.compile(r"(?:^|(?<=[\s;&|(]))(?:function\s+([^\s()]+)(?:\s*\(\s*\))?|([^\s()]+)\s*\(\s*\))"
                           r"\s*[{(]")
UNSUBSTITUTED = re.compile(r"\$\{(?!(?:[@*#]|\d+)\})[#!]?[\d@*_]|(?<![\w-])(?:shift|set|getopts|for\s+\w+(?!\s+in\b))(?![\w-])|<<|esac|BASH_ARG|\$_(?!\w)")
POSITIONAL = re.compile(r'"\$(?:\{([@*]|\d+)\}|([@*]|\d))"|\$(?:\{([@*#]|\d+)\}|([@*#]|\d))')
# @req> REQ-75038049@zv2WExRPUXOy 6vfbgw
ENV_CHANGE = re.compile(r"(?:^|[\s;&|(\n`{}/$])(?:[A-Za-z_]\w*(?:\[[^]]*\])?\+?=|(?:env|unset|set|"
                        r"export|declare|typeset|readonly|local|read|readarray|mapfile|getopts|let|"
                        r"eval|exec|source|for|select|hash|coproc|wait|alias|\.)(?=[\s<]|$)"
                        r"|printf(?:\s+-\S+)*?\s+-v|[A-Za-z_][\w.-]*\s*\(\s*\))|\$\{\w+(?:\[[^]]*\])?:?=")
CALL = {"changes_environment": True}
PASS_RECORD_PATH = ".reqctl/pass.json"
# @req> REQ-87108792@K7z-CFNGy8V_ sn4inx
PASS_RECORD = re.compile(r"(?<![\w.-])\.reqctl/+pass\.json(?![\w.-])")
# @req+ REQ-62315271@1tyDGuqT4pyh 6l7opq
PASS_UNRECORDED = (
    "{what} blocked: the branch changes files outside requirements/, and {fault}.\n"
    "Run the pre-pr pass on HEAD ({head}), then `reqctl record-pass` to write the record naming "
    "it, and open the pull request with no commit in between."
)
PASS_UNCOMPARED = (
    "{what} blocked: the guard cannot tell whether the branch changes a file outside "
    "requirements/, because git cannot compare HEAD with refs/remotes/origin/HEAD here.\n"
    "Run the call inside the repository the pull request is for, after `git fetch origin`."
)
# @req- 6l7opq
PASS_WRITE = (
    "Writing the pass record blocked: {target}\n"
    "Only `reqctl record-pass` writes .reqctl/pass.json: finish the pre-pr pass, then run it."
)
# @req> REQ-59919160@eEBU6tuB77Dq v6s3eb
WRITERS = ("rm", "mv", "cp", "ln", "chmod", "chown", "touch", "mkdir", "rmdir", "tee", "install",
           "rsync", "truncate", "dd", "unlink", "sed", "perl", "tar", "unzip", "patch", "cpio",
           "gzip", "gunzip", "bzip2", "xz", "zstd", "ed", "split", "shred", "sort", "curl", "wget")
READ_WRITES = re.compile(r"^\s*(?:tree|less|file)\s(?:.*\s)?(?:-[A-Za-z]*[oOC]|--(?:log|LOG)-[fF]|--compile)"
                         r"|\s--(?:pre|pager|hostname-bin)\b")

PUSH_VALUED = ("-o", "--push-option", "--receive-pack", "--exec", "--repo", "--recurse-submodules")
CONFIG_NAMED = re.compile(r"config|mirror|--mi|include|requireforce|(?<![\w.-])\.git\b",
                          re.IGNORECASE)
CONFIGURED_IN_CALL = (
    "git push blocked: the same call names {found}, so the guard cannot read the config "
    "git push runs with.\nChange the config in a call of its own, then run git push."
)
CALL_TEXT: dict = {"said": {}, "identity": set(), "functions": set(), "bodies": {},
                   "written": {}, "running": set(), "calling": []}
IDENTITY_SECTIONS = ("user", "author", "committer")
GH_VALUED = ("-X", "--method", "-f", "--raw-field", "-F", "--field", "--input", "-H",
             "--header", "-q", "--jq", "-t", "--template", "--hostname", "--cache",
             "-p", "--preview")
HTTP_BODY = ("-d", "--data", "--data-raw", "--data-binary", "--data-ascii", "--json",
             "--post-data", "--body-data")
HTTP_SENDS = (*HTTP_BODY, "--data-urlencode", "-F", "--form", "-T", "--upload-file",
              "--post-file", "--body-file")
HTTP_VALUED = ("-X", "--request", "--method", *HTTP_SENDS, "-H", "--header", "-o",
               "--output", "-u", "--user", "--url", "-K", "--config")
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
HTTPIE = ("http", "https", "xh", "xhs")
GITHUB_API = re.compile(
    r"(?<![\w.-])(?:https?:/+)?(?:[^/\s@'\"]*@)?api\.github\.com\.?(?::\d+)?(/\S*)?$",
    re.IGNORECASE)
BRANCH_MUTATION = re.compile(r"\b(?:createCommitOnBranch|updateRefs?|deleteRef|mergeBranch)\b")
CONNECTOR_WRITE = re.compile(
    r"github.*__\w*(?:create|update|upsert|push|delete|commit)\w*_(?:files?|commits?|refs?)$",
    re.IGNORECASE)
RUNNERS = {"python": "c", "node": "ep", "perl": "eE", "ruby": "e", "source": "", ".": "",
           **dict.fromkeys((*SHELLS, "fish"), "cs")}
SCRIPT_RUNNERS = ("pdb", "cProfile", "profile", "trace", "pytest", "ipython", "IPython", "ipdb",
                  "pudb", "debugpy", "coverage", "unittest")
SCRIPT_RUNNER_VALUED = {"pytest": ("-k", "-m")}
PROGRAMS = tuple(tool for tool, inline in RUNNERS.items() if inline and tool not in SHELLS)
PROGRAM_WORD = re.compile(r"[^\s'\"`();|&<>]+")
RUN_VALUED = {"python": ("-W", "-X", "-m", "--check-hash-based-pycs"),
              "node": ("-r", "--require", "--import", "--loader"), "perl": ("-I",), "ruby": ("-E", "-I", "-r"),
              **dict.fromkeys(SHELLS, ("-o", "-O", "--rcfile", "--init-file")),
              "fish": ("-o", "-O", "--rcfile", "--init-file", "-C", "--init-command")}
SEARCH_VALUED = {
    "grep": ("-A", "-B", "-C", "-D", "-d", "-e", "-f", "-m", "--exclude", "--exclude-dir",
             "--include", "--label", "--max-count", "--context", "--after-context",
             "--before-context", "--regexp", "--file", "--devices", "--directories",
             "--binary-files"),
    "rg": ("-A", "-B", "-C", "-E", "-M", "-T", "-d", "-e", "-f", "-g", "-j", "-m", "-r", "-t",
           "--glob", "--iglob", "--type", "--type-not", "--type-add", "--type-clear",
           "--max-depth", "--max-count", "--max-columns", "--max-filesize", "--context",
           "--after-context", "--before-context", "--regexp", "--file", "--replace", "--sort",
           "--sortr", "--threads", "--encoding", "--engine", "--path-separator",
           "--context-separator", "--field-match-separator", "--field-context-separator",
           "--pre", "--pre-glob", "--ignore-file", "--dfa-size-limit", "--regex-size-limit",
           "--hostname-bin", "--hyperlink-format", "--colors", "--color"),
    "ag": ("-A", "-B", "-C", "-G", "-g", "-m", "-p", "-W", "--after", "--before", "--context",
           "--file-search-regex", "--max-count", "--depth", "--ignore", "--ignore-dir",
           "--path-to-ignore", "--pager", "--workers", "--width", "--color-line-number",
           "--color-match", "--color-path"),
    "ack": ("-A", "-B", "-C", "-g", "-m", "--after-context", "--before-context", "--context",
            "--max-count", "--type", "--type-set", "--type-add", "--type-del", "--ignore-dir",
            "--noignore-dir", "--ignore-file", "--output", "--match", "--pager", "--files-from",
            "--color-filename", "--color-match", "--color-lineno"),
    "pcregrep": ("-A", "-B", "-C", "-d", "-D", "-e", "-f", "-m", "-N", "--after-context",
                 "--before-context", "--context", "--directories", "--devices", "--regex", "--file",
                 "--exclude", "--exclude-dir", "--include", "--include-dir", "--exclude-from",
                 "--include-from", "--file-list", "--buffer-size", "--max-buffer-size", "--label",
                 "--locale", "--newline", "--om-separator", "--max-count"),
    "git": ("-e", "-f", "-A", "-B", "-C", "-m", "--max-count", "--max-depth", "--threads",
            "--after-context", "--before-context", "--context")}
SEARCH_ALIASES = {"egrep": "grep", "fgrep": "grep", "pcre2grep": "pcregrep"}
NAMES_ONLY = {"grep": (), "pcregrep": (), "rg": ("--files", "--type-list", "--help", "-h", "--version", "-V"),
              "ag": ("-g", "--list-file-types", "--help", "-h", "--version", "-V"),
              "ack": ("-f", "-g", "--help", "--help-types", "--version")}
PATTERN_GIVEN = {"grep": ("-e", "-f", "--regexp", "--file"), "pcregrep": ("-e", "-f", "--regex", "--file"),
                 "rg": ("-e", "-f", "--regexp", "--file"), "ag": (), "ack": ("--match",)}
# @req> REQ-54260750@MTrWbA9_HZWY g43xgl
TREE_EXCLUSIONS = {"grep": ", or add --exclude-dir=requirements", "rg": ", or add -g '!requirements'",
                   "git": ", or add the pathspec ':!requirements' after --"}
EXCLUDED_BY = ("--exclude", "--exclude-dir")
GLOBBED_BY = ("-g", "--glob", "--iglob")
SETTERS = ("export", "declare", "typeset", "local", "readonly")
ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=")
ASSIGNED = re.compile(r"(?<![\w$])([A-Za-z_]\w*)\s*(?:\[[^]]*\])?\s*(?:[-+*/%&|^]|<<|>>)?=(?!=)"
                      r"|(?<![\w$])([A-Za-z_]\w*)\s*(?:\+\+|--)|(?:\+\+|--)\s*([A-Za-z_]\w*)"
                      r"|\$\{([A-Za-z_]\w*)(?:\[[^]]*\])?:=")
NAME_SETTERS = (*SETTERS, "read", "getopts", "unset", "coproc", "let")
SETTING_FLAGS = {"printf": "-v", "wait": "-p"}
CODE_RUNNERS = ("eval", "source", ".", "trap", "builtin", "enable", "fc", "mapfile", "readarray",
                "alias", "bind", "complete")
FOR_HEADER = re.compile(r"\s*for\s+([A-Za-z_]\w*)\s+in(?:\s.*)?")
LOOP_NAME = re.compile(r"(?<![\w-])(?:for|select)\s+([A-Za-z_]\w*)")
USED = re.compile(r"\$\{?([A-Za-z_]\w*)")
LITERAL_VALUE = re.compile(r"[^\s$`*?\[\]{}~()\\'\"]*")
REBASE_VALUED = ("--onto", "-s", "--strategy", "-X", "--strategy-option", "-x", "--exec",
                 "--whitespace", "-C", "--empty", "--trailer")
ROOT_QUOTED = re.compile(rf"""(['"`])(?:\.\.?/)*{CORPUS_ROOT_NAME}/?\1""")
LAUNCHERS = ("uv", "pipx", "poetry", "pdm", "hatch", "rye", "pipenv")
GH_CONFIG_HOMES = ("GH_CONFIG_DIR", "XDG_CONFIG_HOME", "HOME")
CURL_HOMES = ("CURL_HOME", "XDG_CONFIG_HOME", "HOME")
CURL_CONFIG_LINE = re.compile(r"(-{0,2}[A-Za-z0-9][\w-]*)(?:\s*[=:]\s*|\s+|$)(.*)")


def named_paths(value, keys=PATH_KEY, key=""):
    if isinstance(value, str):
        # @req> REQ-38099593@mJ9vnM77-RdT okrfi5
        # @req> REQ-68392771@WJbbGhVR9pq9 bmmpeb
        if keys.search(key) and len(value) > INPUT_LIMIT:
            deny(LONG_INPUT.format(key=key, length=len(value)))
        return [value] if keys.search(key) else []
    if isinstance(value, dict):
        return [found for k, v in value.items() for found in named_paths(v, keys, k)]
    if isinstance(value, list):
        return [found for v in value for found in named_paths(v, keys, key)]
    # @req> REQ-18701923@7CvKXOjSI6Kb pbu5yx
    if keys.search(key) and not isinstance(value, bool):
        deny(UNREADABLE.format(what=f"the {key} field"))
    return []


def decoded(text):
    for _ in range(3):
        text = unquote(text)
    return text


def url_paths(found):
    spelled = decoded(found.replace("\\", "/"))
    paths = ["/" + spelled[5:].lstrip("/")]
    try:
        paths.append(urlsplit(spelled).path)
    except ValueError:
        pass
    return paths


def file_urls(value):
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [path for v in value for path in file_urls(v)]
    if not isinstance(value, str):
        return []
    return [path for text in (value, re.sub(r"[\t\r\n]", "", value))
            for found in FILE_URL.findall(text) for path in url_paths(found)]


def bare_paths(value):
    if isinstance(value, str):
        return [value] if len(value) <= INPUT_LIMIT and PATH_SHAPE.fullmatch(value) else []
    items = value.values() if isinstance(value, dict) else value if isinstance(value, list) else []
    return [found for v in items for found in bare_paths(v)]


def flatten(text: str, parents=True) -> str:
    previous = None
    while previous != text:
        previous = text
        text = REDUNDANT.sub("/", text)
        text = PARENT.sub(r"\1", text) if parents else text
    return text


def deny(reason: str) -> None:
    # @req> REQ-60211288@pREpt1tBYPFJ tvcxjf
    decision = json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
    ).encode()
    # @req+ REQ-51060455@Z5EVUURxm1nV kfua34
    try:
        while decision:
            decision = decision[os.write(1, decision):]
    except OSError:
        # @req+ REQ-15535068@j58MkfsvW9OK 76xt5k
        refusal = reason.encode(errors="replace")
        try:
            while refusal:
                refusal = refusal[os.write(2, refusal):]
        except OSError:
            pass
        # @req- 76xt5k
        # @req> REQ-29713167@M7nLInYBwBo2 gamoti
        sys.exit(2)
    sys.exit(0)
    # @req- kfua34


def scan(cmd: str, joins=None) -> list[list[str]]:
    commands, pipeline, pending = [], [], []
    buf: list[str] = []
    held: list[str] = []
    bodies: list[list[str]] = []
    nest: list[str] = []
    subscripts: list[list[int]] = []
    loose: list[int] = []
    joins = [] if joins is None else joins
    quote = None
    lines = cmd.split("\n")
    row = 0

    def joined(segment):
        return "".join(chunk if isinstance(chunk, str) else "".join(chunk) for chunk in segment)

    def cut_segment():
        pipeline.append([*held, *buf, *bodies])
        for chunks in (held, buf, bodies):
            chunks.clear()

    def shifting():
        enclosing = next((at for at in range(len(nest) - 1, -1, -1) if nest[at] != "("), -1)
        return bool(subscripts and subscripts[-1][0] > enclosing) or (
            enclosing >= 0 and nest[enclosing] in ("((", "$[", "${", '"{'))

    def left_open():
        if any(saw for at, saw in subscripts if at >= len(nest)):
            deny(UNREADABLE.format(what="a << in a subscript left open"))
        subscripts[:] = [entry for entry in subscripts if len(nest) > entry[0]]
        loose[:] = [at for at in loose if len(nest) > at]

    def cut_command(join=";"):
        cut_segment()
        if any(joined(s).strip() for s in pipeline):
            commands.append([s for s in pipeline if joined(s).strip()])
            joins.append(join)
        pipeline.clear()

    while row < len(lines):
        line, i, closed = lines[row], 0, -1
        while i < len(line):
            char = line[i]
            if quote:
                if quote != "'" and char == "\\" and i + 1 < len(line):
                    buf.append(line[i:i + 2])
                    i += 2
                    continue
                if quote == '"' and line.startswith(("$(", "${"), i):
                    nest.append('"' + line[i + 1])
                    quote = None
                    buf.append(line[i:i + 2])
                    i += 2
                    continue
                buf.append(char)
                if char == quote[-1]:
                    quote = '"' if quote == '"`' else None
                elif quote == '"' and char == "`":
                    quote = '"`'
                i += 1
                continue
            if char in "'\"`":
                quote = opened_quote(char, buf)
                buf.append(char)
                i += 1
                continue
            if char == "\\" and i + 1 < len(line):
                buf.append(line[i:i + 2])
                i += 2
                continue
            if nest[-1:] in (["${"], ['"{']):
                if char == "}":
                    quote = '"' if nest.pop() == '"{' else None
                elif buf[-1:] == ["$"] and char in "({":
                    nest.append("$" + char)
                buf.append(char)
                i += 1
                continue
            if char == "#" and (not buf or buf[-1] in (" ", "\t", "(", ";", "&", "|", "$(")
                                or closed == i - 1):
                break
            if char == "{" and buf[-1:] == ["$"]:
                nest.append("${")
                buf.append(char)
                i += 1
                continue
            if char == "<" and line.startswith("<<", i) and subscripts and subscripts[-1][0] > max(
                    (at for at in range(len(nest)) if nest[at] != "("), default=-1):
                subscripts[-1][1] = True
            if char == "<" and not shifting() and loose and loose[-1] == len(nest) and (
                    heredoc_at(line, i)):
                deny(UNREADABLE.format(what="a << after a [ the guard cannot place"))
            if char == "<" and not shifting() and (heredoc := heredoc_at(line, i)):
                delimiter, _, dash, end = heredoc
                slot: list[str] = []
                bodies.append(slot)
                pending.append((delimiter, dash, slot, sum(entry != "(" for entry in nest)))
                buf.append(line[i:end])
                i = end
                continue
            if char == ")" and nest[-1:] not in ([], ["$["]):
                closed = i if nest[-1] == "(" else closed
                quote = '"' if nest.pop() == '"(' else None
            elif char == "]" and subscripts and subscripts[-1][0] == len(nest):
                subscripts.pop()
            elif char == "]" and loose and loose[-1] == len(nest):
                loose.pop()
            elif char == "]" and nest[-1:] == ["$["]:
                nest.pop()
            elif char == "(":
                nest.append("$(" if buf[-1:] in (["$"], ["<"], [">"])
                            else "((" if buf[-1:] in (["("], ["$("]) else "(")
            elif char == "[" and buf[-1:] == ["$"]:
                nest.append("$[")
            elif char == "[" and ASSIGNED_NAME.fullmatch("".join(buf)):
                subscripts.append([len(nest), False])
            elif char == "[" and buf[-1:] and (buf[-1].isalnum() or buf[-1] in ("_", "]")):
                loose.append(len(nest))
            elif char == ")" and not nest:
                cut_command("&&")
            if nest:
                buf.append(char)
                i += 1
                continue
            # @req> REQ-54260750@MTrWbA9_HZWY 5wgwq2
            if char == "|" and buf[-1:] == [">"]:
                buf.append(char)
                i += 1
                continue
            if char == "|" and line[i:i + 2] != "||":
                cut_segment()
                i += 2 if line[i:i + 2] == "|&" else 1
                continue
            if char in ";&|":
                join = char * 2 if line[i + 1:i + 2] == char else char
                cut_command(join)
                i += len(join)
                continue
            buf.append(char)
            i += 1
        if quote:
            buf.append("\n")
            row += 1
            continue
        if buf and buf[-1] == "\\":
            if pending or buf[-2:-1] == ["<"]:
                deny(UNREADABLE.format(what="a heredoc continued onto the next line"))
            buf.pop()
            row += 1
            continue
        if pending and sum(entry != "(" for entry in nest) <= min(depth for *_, depth in pending):
            for delimiter, dash, slot, _ in pending:
                end = next((at for at in range(row + 1, len(lines))
                            if (lines[at].lstrip("\t") if dash else lines[at]) == delimiter),
                           len(lines))
                slot.append("\n" + "\n".join(lines[row + 1:end + 1]))
                row = end
            pending.clear()
        left_open()
        if nest:
            held.append("".join(buf) + ";")
            buf.clear()
        else:
            cut_command()
        row += 1
    left_open()
    if any(saw for _, saw in subscripts):
        deny(UNREADABLE.format(what="a << in a subscript left open"))
    cut_command()
    return [[joined(s) for s in p] for p in commands]


def opened_quote(char, before):
    run = next((i for i, chunk in enumerate(reversed(before)) if chunk != "$"), len(before))
    return "$'" if char == "'" and run % 2 else char


def heredoc_at(text, at):
    found = HEREDOC.match(text, at)
    if not found:
        return None
    word, quoted, i = [], False, found.end()
    while i < len(text) and text[i] not in " \t\n;&|()<>" and text[i:i + 2] not in ("\\", "\\\n"):
        dollar = text[i] == "$" and text[i + 1:i + 2] in ("'", '"')
        char = text[i + dollar]
        if char == "\\":
            word.append(text[i + 1])
            quoted, i = True, i + 2
            continue
        if char not in "'\"":
            if char == "`" or text.startswith(("$(", "${"), i):
                break
            take = 1 + text.startswith("$$", i)
            word.append(text[i:i + take])
            i += take
            continue
        shut = QUOTED_TO[opened_quote(char, "$" * dollar)].match(text, i + dollar + 1)
        held = shut and shut[0][:-1]
        if not shut or char == "'" and dollar and "\\" in held or char == '"' and any(
                mark in held for mark in ("$(", "${", "`")):
            break
        word.append(re.sub(r'\\([$`"\\])', r"\1", held.replace("\\\n", ""))
                    if char == '"' else held)
        quoted, i = True, shut.end()
    else:
        return ("".join(word), quoted, found[1] == "-", i) if word else None
    deny(UNREADABLE.format(what="the heredoc delimiter " + text[found.end():].partition("\n")[0]))


def end_of(text, at):
    if text[at] == "`":
        found = TICKED.match(text, at + 1)
        return found.end() if found else len(text)
    opener = text[at] if text[at] == '"' else text[at + 1]
    shut, i, depth = {'"': '"', "(": ")", "{": "}"}[opener], at + 1 + (opener != '"'), 1
    while i < len(text):
        char = text[i]
        if char == "\\":
            i += 2
        elif char == "`" or text.startswith(("$(", "${"), i) or char == '"' != opener:
            i = end_of(text, i)
        elif char == "'" and opener != '"':
            found = QUOTED_TO[opened_quote(char, text[at:i])].match(text, i + 1)
            i = found.end() if found else len(text)
        else:
            i += 1
            depth += (char == "(" == opener) - (char == shut)
            if not depth:
                return i
    return len(text)


@functools.cache
def masked(cmd):
    out, quote = [], None
    i = 0
    while i < len(cmd):
        char = cmd[i]
        if quote:
            if quote in ('"', "$'") and char == "\\" and i + 1 < len(cmd):
                out.append("__")
                i += 2
                continue
            if quote == '"' and (char == "`" or cmd.startswith(("$(", "${"), i)):
                end = end_of(cmd, i)
                out.append("_" * (end - i))
                i = end
                continue
            out.append("_" if char != quote[-1] else char)
            quote = None if char == quote[-1] else quote
        elif char == "\\" and i + 1 < len(cmd):
            out.append(cmd[i:i + 2])
            i += 2
            continue
        elif char in "'\"":
            quote = opened_quote(char, out)
            out.append(char)
        else:
            out.append(char)
        i += 1
    return "".join(out)


def heading(part):
    cut = masked(part).find("\n")
    return part if cut < 0 else part[:cut]


def groups(text, opened=()):
    found, stack, pending, starts, i, dollars, last = [], list(opened), [], [], 0, 0, ""
    while i < len(text):
        char, top, step, size = text[i], (stack or [""])[-1], 1, len(stack)
        if char == "\\":
            step = 2
        elif char == "`":
            closing = TICKED.match(text, i + 1)
            step = (closing.end() if closing else len(text)) - i
            if not starts:
                found.append(re.sub(r"\\([\\`$])", r"\1", text[i + 1:i + step - bool(closing)]))
        elif top in ('"', "<<"):
            if char == top:
                stack.pop()
            elif text.startswith(("$(", "${"), i):
                step = 2
                stack.append(text[i + 1])
        elif char == "\n" and pending:
            for delimiter, literal, dash in pending:
                end = re.compile("\n" + "\t*" * dash + re.escape(delimiter) + "$", re.MULTILINE).search(text, i)
                if not literal and not starts:
                    found += groups(text[i + 1:end.start() if end else len(text)], ["<<"])
                i = end.end() if end else len(text)
            pending.clear()
            continue
        elif char == "'":
            closing = QUOTED_TO["$'" if dollars % 2 else "'"].match(text, i + 1)
            step = (closing.end() if closing else len(text)) - i
        elif char == "#" and text[i - 1:i] in ("", " ", "\t", "\n", ";", "&", "|", "("):
            end = text.find("\n", i)
            step = (end if end >= 0 else len(text)) - i
        elif char == '"':
            stack.append(char)
        elif char == ")" and top == "(" or char == "}" and top == "{":
            stack.pop()
        elif char == ")" and top == "case" and starts:
            found.append(text[starts[-1]:i])
        elif char == "(" or char == "{" and last == "$":
            stack.append(char)
        elif keyword := CASE.match(text, i):
            if keyword[0] == "case":
                stack.append("case")
            elif top == "case":
                stack.pop()
            step = 4
        elif char == "<" and (heredoc := heredoc_at(text, i)):
            pending.append(heredoc[:3])
            step = heredoc[3] - i
        if len(stack) > size and stack[-1] == "(":
            starts.append(i + step)
        elif len(stack) < size and top == "(":
            body = text[starts.pop():i]
            if not starts:
                found.append(body)
        dollars = dollars + 1 if char == "$" and step == 1 else 0
        last = text[i:i + step]
        i += step
    if starts:
        found.append(text[starts[0]:])
    return found


def unescaped(text):
    hidden = masked(text)
    return "".join(char for at, char in enumerate(text) if hidden[at] != "\\" or not ESCAPE.match(text, at))


@functools.cache
def nested(part):
    at = COMPOUND.match(masked(part)).end()
    # @req> REQ-38681394@OH393HQiAa22 ycqg7v
    if not at or FOR_HEADER.fullmatch(masked(heading(part))):
        return groups(part)
    return [part[at:], *groups(part[:at])]


def paired(scripts, told):
    return zip(scripts, told if len(told) == len(scripts) else scripts)


def tokens_of(part):
    words, buf, quote, seen, escaped, dollars, i = [], [], None, False, False, 0, 0
    while i < len(part):
        char = part[i]
        i += 1
        if escaped:
            buf.append(char)
            escaped, dollars = False, 0
            continue
        if char == "\\" and quote != "'" and (quote != '"' or part[i:i + 1] in ("$", "`", '"', "\\", "\n")):
            escaped = True
            continue
        if quote in (None, '"') and (char == "`" or part.startswith(("$(", "${"), i - 1)):
            end = end_of(part, i - 1)
            buf.append(part[i - 1:end])
            i, dollars = end, 0
            continue
        if quote:
            if char == quote[-1]:
                quote = None
            else:
                buf.append(char)
            continue
        if char in "'\"":
            quote = opened_quote(char, ["$"] * dollars)
            del buf[len(buf) - len(quote) + 1:]
            seen, dollars = True, 0
            continue
        dollars = dollars + 1 if char == "$" else 0
        if char.isspace():
            if buf or seen:
                words.append("".join(buf))
                buf, seen = [], False
            continue
        if char in "<>" and (buf or seen) and buf[-1:] not in (["<"], [">"]) and (
                seen or not "".join(buf).isdigit()):
            words.append("".join(buf))
            buf, seen = [], False
        buf.append(char)
    return words + ["".join(buf)] if buf or seen else words


@functools.cache
def argv(said):
    words, bare = tokens_of(said), tokens_of(masked(said))
    if len(words) != len(bare):
        return words, bare
    kept, pairs = [], zip(words, bare)
    for word, mask in pairs:
        if not REDIRECTION.match(mask) or SUBSHELL.match(mask):
            kept.append((word, mask))
        elif REDIRECTION.fullmatch(mask):
            next(pairs, None)
    return [word for word, _ in kept], [mask for _, mask in kept]


def invoked(words):
    i = 0
    while i < len(words) and (os.path.basename(words[i]) in WRAPPERS or "=" in words[i]
                              or REDIRECTION.match(words[i]) or (i and (
            words[i].startswith("-") or words[i][:1].isdigit()
            or words[i - 1].startswith("-") and not judged(words[i])))):
        i += 2 if REDIRECTION.fullmatch(words[i]) else 1
    if i < len(words) and not judged(words[i]) and os.path.basename(words[i]) not in WRITES_NOTHING:
        i = next((j for j in range(i, len(words))
                  if os.path.basename(words[j]) in ("rm", "find") or posing(words[j:])
                  or DASHED_GIT.fullmatch(os.path.basename(words[j])) and judged(words[j])
                  or os.path.basename(words[j]) == "git" and j + 1 < len(words)
                  and (words[j + 1].startswith("-") or words[j + 1] in JUDGED_GIT
                       or EXPANSION.search(words[j + 1]))), i)
    if posing(words[i:]):
        return ["git", *words[i + 1:]]
    return [os.path.basename(words[i]), *words[i + 1:]] if i < len(words) else []


def judged(word):
    name = os.path.basename(word)
    return name in JUDGED or bool(DASHED_GIT.fullmatch(name)) and name[4:] in (*JUDGED_GIT, *MOVERS)


def posing(words):
    return len(words) > 1 and EXPANSION.search(words[0]) is not None and words[1] in JUDGED_GIT


def git_split(words):
    called = invoked(words)
    if not called or called[0] != "git":
        return None
    i = 1
    while i < len(called) and called[i].startswith("-"):
        i += 2 if called[i] in GIT_VALUED else 1
    if i >= len(called):
        return None
    return words[:len(words) - len(called)], called[1:i], called[i], called[i + 1:]


def git_subcommand(words):
    split = git_split(words)
    return (split[2], split[3]) if split else (None, [])


def located(words, here):
    prefix, options = git_split(words)[:2]
    assigned = dict(word.split("=", 1) for word in prefix if "=" in word)
    settings = {name: value for name, value in assigned.items()
                if name in READ_ENV or name.startswith(COMMAND_CONFIG)}
    where = [word for at, word in enumerate(options)
             if word.partition("=")[0] in READ_OPTIONS or word in READ_FLAGS
             or at and options[at - 1] in READ_OPTIONS]
    hidden = next((word for word in prefix if word.startswith("-") or "=" in word and (
        not word.split("=", 1)[0].isidentifier() or word.split("=", 1)[0] in CONFIG_HOMES)),
        None) or next((word for word in [*prefix, *options]
                       if "{" in word.replace("{}", "")), None) or next(
        (word for word in options if word.startswith("--config-env")), None) or next(
        (word for word in [*where, *settings.values()] if "$" in word or "`" in word), None)
    if not here or hidden:
        deny(UNREADABLE.format(what=f"which repository git reaches past {hidden}" if hidden
                               else "the folder the command runs in"))
    return here, [os.path.expanduser(word) for word in where], settings


# @req> REQ-38099593@mJ9vnM77-RdT bc4mmq
def searched(part):
    words = tokens_of(part.split("\n", 1)[0])
    tool, rest = (("git grep", words[2:]) if words[:2] == ["git", "grep"]
                  else (words[0], words[1:]) if words[:1] and words[0] in SEARCHES
                  else (None, []))
    for word in rest:
        name = word.split("=", 1)[0]
        short = OPENS_PAGER.match(word)
        if short or (len(name) > 2 and any(flag.startswith(name) for flag in RUNS_PROGRAM)):
            return tool, short.group() if short else name
    return tool, None


# @req> REQ-38099593@mJ9vnM77-RdT dek4pk
def unreadable(part):
    quote = None
    for char in part:
        if char in "'\"" and quote in (None, char):
            quote = None if quote else char
        elif (char in "\\$`" and quote != "'") or (char in "{<()" and not quote):
            return f"'{char}'"
    return "a line break" if "\n" in part else None


# @req> REQ-38099593@mJ9vnM77-RdT j6ubo7
def only_reads(words):
    tool, rest = (words[0], words[1:]) if words else ("", [])
    if tool == "sort":
        return not any(SORT_WRITES.match(word) for word in rest)
    if tool == "uniq":
        return ("--" not in rest and not GLOB_CHAR.search(" ".join(rest))
                and sum(word == "-" or not word.startswith("-") for word in rest) < 2)
    return tool in WRITES_NOTHING


def lists_files(words):
    return (any(len(name) > 2 and any(flag.startswith(name) for flag in LISTS_FILES)
                for name in (word.split("=", 1)[0] for word in words if word.startswith("--")))
            or words[:1] == ["file"] and short_flagged(words[1:], "f"))


# @req+ REQ-22704490@u7IClIQOfStA cwhf55
@functools.cache
def find_lists(text):
    return bool(FIND_ALONE.fullmatch(text)) and all(
        not word.startswith("-") or word in FIND_READS for word in shlex.split(text))
# @req- cwhf55


def only_lists(said):
    return CALL.get("bash") and all(map(find_lists, (said, *CALL_TEXT["said"])))


def sink_runs(words):
    tool, *rest = words or [""]
    if tool == "awk":
        return any(word.startswith(AWK_PROGRAM_FILE) or (
            not word.startswith("-") and AWK_RUNS.search(word)) for word in rest)
    if tool != "sed":
        return False
    scripts, args = [], iter(rest)
    for word in args:
        if word in ("-e", "--expression"):
            scripts.extend(itertools.islice(args, 1))
        elif word.startswith("--expression="):
            scripts.append(word.partition("=")[2])
        elif word.startswith("-") and not SED_QUIET.fullmatch(word):
            return True
        elif not word.startswith("-") and not scripts:
            scripts.append(word)
    return not scripts or not all(SED_SCRIPT.fullmatch(script) for script in scripts)


# @req> REQ-38099593@mJ9vnM77-RdT 4h5lnn
def names_citation(cmd):
    reach = [{"split"}] + [set() for _ in OPENER]
    for admits, word, split in pattern_atoms(cmd.replace("\\\n", "")):
        if reach[-1] and not word:
            return True
        step = [set() for _ in reach]
        for matched, gaps in enumerate(reach[:-1]):
            for gap in gaps - {"plain"}:
                step[matched].add("split" if split else "plain" if gap == "empty" else gap)
                if OPENER[matched] in admits or OPENER[matched].upper() in admits:
                    step[matched + 1].add("empty")
        reach = step
    return bool(reach[-1])


def pattern_atoms(cmd):
    at, closing = 0, cmd.rfind("]")
    while at < len(cmd):
        if grouping := GROUPING.match(cmd, at):
            at = grouping.end()
            continue
        char, split = cmd[at], cmd[at] in SPLITS
        if at < closing and (bracket := PATTERN_BRACKET.match(cmd, at)):
            admits = bracket_admits(*bracket.group(1, 2))
            word = admits.isdisjoint(SIGNS)
            at = bracket.end()
        elif escape := PATTERN_ESCAPE.match(cmd, at):
            admits, word, split, at = escaped_admits(escape), False, escape[9] in set(SPLITS), escape.end()
        else:
            admits = WILDCARD if char == "." else char
            word, at = char.isalnum() or char == "_", at + 1
        yield admits, word and not QUANTIFIER.match(cmd, at), split


def escaped_admits(escape):
    code = next((int(digits, base) for digits, base in zip(escape.groups(), ESCAPE_BASES) if digits), None)
    if code is not None:
        return chr(code) if code <= sys.maxunicode else WILDCARD
    if letter := escape[8]:
        return ESCAPE_CLASSES.get(letter[0], WILDCARD if letter[0].isupper() else letter[0])
    return escape[9]


def bracket_admits(negated, body):
    if negated or "\\" in body:
        return WILDCARD
    named = list(PATTERN_CLASS.finditer(body))
    if any(found[1] == ":" and found[2] not in CLASSES for found in named):
        return WILDCARD
    rest = PATTERN_CLASS.sub("", body)
    ranges = [(rest[at], rest[at + 2]) for at in range(len(rest) - 2) if rest[at + 1] == "-"]
    return frozenset(char for char in WILDCARD if char in rest or any(
        low <= char <= high for low, high in ranges) or any(
        CLASSES[found[2]](char) if found[1] == ":" else found[2] == char for found in named))


MESSAGE_HEAD = re.compile(
    r"(?:\A|(?<=[;(\n])|(?<=(?<![<>])[&|]))[ \t]*(?:git(?:[ \t]+-C[ \t]+[^\s;&|()<>]+)?[ \t]+(?P<git>commit)"
    r"|gh[ \t]+(?:(?:pr|issue)[ \t]+(?:create|edit|comment)|pr[ \t]+review))(?=[ \t\n;&|)]|\Z)")
MESSAGE_FLAGS = {"commit": (("-m", "--message"), ("-F", "--file")),
                 None: (("-t", "--title", "-b", "--body"), ("-F", "--body-file"))}
SHELL_WORD = re.compile(r"[^\s;&|()<>`]+")
BLANKS = re.compile(r"[ \t]*")
LITERAL_TEXT = re.compile(r"'[^']*'|\"[^\"$`\\]*\"")


def message_words(cmd, m, at):
    words, doc = [], None
    while True:
        at = BLANKS.match(m, at).end()
        if opened := heredoc_at(cmd, at):
            doc, at = opened, opened[3]
            continue
        if not (word := SHELL_WORD.match(m, at)):
            return words, doc
        words.append(word.span())
        at = word.end()


def heredoc_body(cmd, m, doc):
    word, quoted, dash, end = doc
    begins = m.find("\n", end) + 1
    closing = begins and m[begins - 2] != "\\" and re.compile("^" + "\t*" * dash + re.escape(word) + "$", re.MULTILINE).search(cmd, begins)
    if closing and (quoted or not any(c in cmd[begins:closing.start()] for c in "$`\\")):
        return begins, closing.start()
    return None


# @req> REQ-38099593@mJ9vnM77-RdT xdls2r
# @req> REQ-22704490@u7IClIQOfStA ypnv3w
def messageless(cmd):
    m = masked(cmd)
    docs = HEREDOC.findall(m)
    if len(docs) > 1:
        return cmd
    cuts, body = [], None
    for head in MESSAGE_HEAD.finditer(m):
        if body and body[0] <= head.start() < body[1]:
            continue
        texts, stdin = MESSAGE_FLAGS[head["git"]]
        words, doc = message_words(cmd, m, head.end())
        said = [cmd[start:end] for start, end in words]
        fed = False
        for at, word in enumerate(said):
            value = None
            if word in texts and at + 1 < len(words):
                value = words[at + 1]
            elif flag := next((f for f in texts if f.startswith("--") and word.startswith(f + "=")), None):
                value = (words[at][0] + len(flag) + 1, words[at][1])
            if value and LITERAL_TEXT.fullmatch(cmd[value[0]:value[1]]):
                cuts.append((*value, "''"))
            fed = fed or (word in stdin and said[at + 1:at + 2] == ["-"]) or word in {
                f"{f}=-" for f in stdin if f.startswith("--")}
        if doc and fed:
            if not (body := heredoc_body(cmd, m, doc)):
                return cmd
            cuts.append((*body, ""))
    if docs and not body:
        return cmd
    judged = cmd
    for start, end, put in sorted(cuts, reverse=True):
        judged = judged[:start] + put + judged[end:]
    before, after = (scan(AMP_REDIRECT.sub(" ", flatten(unescaped(text)))) for text in (cmd, judged))
    if list(map(len, before)) != list(map(len, after)) or any(
            old != new and not MESSAGE_HEAD.match(masked(old.lstrip()))
            for olds, news in zip(before, after) for old, new in zip(olds, news)):
        return cmd
    return judged


@functools.cache
def refuse_destructive_push(said):
    # @req+ REQ-60587913@64oissmU4Xo2 4aiv2n
    subcommand, rest = git_subcommand(argv(said)[0])
    if subcommand != "push":
        return
    spelled_out, leftover = itertools.tee(alt for spelled in rest for alt in bounded(spelled))
    for word in itertools.chain(rest, spelled_out):
        name = word.split("=", 1)[0]
        if ((len(name) > 2 and name.startswith("--")
             and any(flag.startswith(name) for flag in PUSH_LONG_DESTRUCTIVE))
                or short_flagged([word], "f") or short_flagged([word], "d")
                or (len(word) > 1 and word[0] in "+:")):
            deny(f"Push with {word} blocked: it rewrites or deletes remote "
                 "history. Ask the owner if that is really wanted.")
    if found := next(filter(expands, leftover), None):
        deny(UNREADABLE.format(what="the braces of " + found))
    if found := next(filter(EXPANSION.search, rest), None):
        deny(UNREADABLE.format(what=f"which words {found} hands git push"))
    # @req- 4aiv2n


# @req> REQ-60587913@64oissmU4Xo2 pdjvkn
def refuse_configured_force(words, here):
    subcommand, rest = git_subcommand(words)
    if subcommand != "push":
        return
    flags, operands = options(rest, PUSH_VALUED)
    place = located(words, here)
    remote = operands[0] if operands else next(
        (value for name, value in flags if name == "--repo"), None)
    keys = git_sees(["config", "--name-only", "--list"], place).splitlines()
    for kind, typed in (("mirror", ["--type=bool"]), ("push", [])):
        for key in dict.fromkeys(key for key in keys if re.fullmatch(rf"remote\..*\.{kind}", key)):
            name = key.removeprefix("remote.").removesuffix(f".{kind}")
            for value in git_sees(["config", *typed, "--get-all", key], place).splitlines():
                if remote in (None, name) and (value == "true" if kind == "mirror" else
                                               not operands[1:] and value.startswith(("+", ":"))):
                    deny(f"Push with {key}={value} blocked: it rewrites or deletes remote "
                         "history. Ask the owner if that is really wanted.")
    if found := config_named(words):
        deny(CONFIGURED_IN_CALL.format(found=found.group()))


def spoken(text):
    return re.sub(r"[\\'\"]", "", ansi_c(text).replace("\\\n", ""))


def config_named(words):
    text = spoken("\n".join(CALL_TEXT["said"]))
    for said in CALL_TEXT["identity"]:
        text = re.sub(r"(?m)(?:^|(?<=[;&|(]))[ \t]*" + r"[ \t]+".join(map(re.escape, said))
                      + r"[ \t]*(?=$|[;&|)])", " ", text)
    for said in own_config(words):
        text = re.sub(r"(?<!\S)" + r"[ \t]+".join(map(re.escape, said)) + r"(?!\S)", " ", text)
    return CONFIG_NAMED.search(text)


def own_config(words):
    prefix, options = git_split(words)[:2]
    said = [[word] for word in prefix if word.startswith(COMMAND_CONFIG)]
    said += [["-c", value] for flag, value in itertools.pairwise(options) if flag == "-c"]
    return [each for each in said if all(map(UNQUOTED_WORD.fullmatch, each))
            and "include" not in " ".join(each).lower()]


def sets_identity(words):
    split = git_split(words)
    return bool(split) and not any(split[:2]) and split[2] == "config" and len(split[3]) == 2 and (
        split[3][0].lower().rpartition(".")[0] in IDENTITY_SECTIONS) and not any(
        word.startswith("-") or not UNQUOTED_WORD.fullmatch(word) for word in split[3])


def left():
    remaining = DEADLINE - time.monotonic()
    if remaining <= 0:
        deny(UNREADABLE.format(what="the call before its time limit"))
    return remaining


def git_reads(args, place, seconds=15):
    here, options, settings = place
    try:
        done = subprocess.run(
            ["git", "--no-optional-locks", "-C", here, *options, "-c", "core.fsmonitor=false",
             *args],
            capture_output=True, text=True, timeout=min(seconds, left()), check=False,
            env={**os.environ, **settings, "UNFILTERED": ""})
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def git_sees(args, place):
    said = git_reads(args, place)
    if said is None:
        here, options, settings = place
        # @req+ REQ-51296881@8h-e1bOYkZtT sidcfn
        moved = [value for flag, value in itertools.pairwise(options) if flag == "-C"]
        unmade = os.path.exists(here) and not all(
            map(os.path.exists, itertools.accumulate(moved, os.path.join, initial=here)))
        deny((UNMADE_FOLDER if unmade else UNREADABLE).format(what="the repository of " + " ".join(
            [*(f"{name}={value}" for name, value in settings.items()), "git -C", here, *options])))
        # @req- sidcfn
    return said


@functools.cache
def git_commands(kinds):
    return set(git_sees([f"--list-cmds={kinds}"], ("/", [], {})).split())


def unfiltered(place):
    listed = git_sees(["config", "--show-scope", "--name-only", "--list"], place)
    drivers = {key.rpartition(".")[0]
               for scope, _, key in (line.partition("\t") for line in listed.splitlines())
               if key.startswith("filter.") and scope not in TRUSTED_SCOPES}
    return [f"--config-env={driver}.{command}=UNFILTERED"
            for driver in sorted(drivers) for command in ("clean", "process")]


def recursion(subcommand, rest, place):
    if subcommand == "clean":
        return None
    flag = next((word for word in reversed(rest) if len(word) > 2 and any(
        full.startswith(word.split("=", 1)[0])
        for full in ("--recurse-submodules", "--no-recurse-submodules"))), None)
    if flag:
        return None if flag.startswith("--no") else flag
    said = git_reads(["config", "--type=bool", "--default", "false", "--get", "submodule.recurse"],
                     place)
    return None if said == "false\n" else "submodule.recurse"


def short_flagged(flags, letter):
    return any(word.startswith("-") and not word.startswith("--")
               and letter in word[1:] for word in flags)


def discarded(subcommand, rest, place, unread, alone):
    separated, after, before, flags, operands, valued = False, [], [], [], [], False
    for word in rest:
        if separated:
            after.append(word)
            continue
        if valued:
            valued = False
            before.append(word)
            continue
        if word == "--":
            separated = True
            continue
        before.append(word)
        if word.startswith("-"):
            flags.append(next((full for full in LONG_FLAGS if len(word) > 2
                               and full.startswith(word.split("=", 1)[0])), word))
        else:
            operands.append(word)
        valued = subcommand == "clean" and word.startswith("-") and (
            not word.startswith("--") and word.find("e") == len(word) - 1
            or len(word) > 2 and "--exclude".startswith(word))
    operands = [*after, *operands]
    forced = unread or any(flag in FORCE for flag in flags) or short_flagged(flags, "f")
    if unread and subcommand != "clean":
        return WHOLE_TREE, False, False, False
    if subcommand == "reset":
        return WHOLE_TREE if {"--hard", "--merge"} & set(flags) else None, False, False, False
    if subcommand == "clean":
        dry = asked = False
        for flag in flags:
            letters = "" if flag.startswith("--") else flag[1:].split("e", 1)[0]
            if flag == "--dry-run" or "n" in letters:
                dry = True
            elif flag.startswith("--no-d") and "--no-dry-run".startswith(flag):
                dry = False
            if flag == "--interactive" or "i" in letters:
                asked = True
            elif flag.startswith("--no-i") and "--no-interactive".startswith(flag):
                asked = False
        if dry or not (forced or asked):
            return None, False, False, False
        if alone and not unread and not valued and all(
                re.fullmatch(r"-[dfxX]*[dfxXe]|--force" if forced else r"-[dixX]*[dixXe]|--interactive", f)
                for f in flags) and (
                git_reads(["clean", "--dry-run", *rest], place) == ""):
            return None, False, False, False
        excludes = short_flagged(flags, "e") or any(f.startswith("--e") for f in flags)
        swept = (UNTRACKED if unread or short_flagged(flags, "x") or (excludes or not alone) and short_flagged(flags, "X")
                 else IGNORED_ONLY if short_flagged(flags, "X") else UNTRACKED_ONLY)
        return (operands if after and not unread else WHOLE_TREE), True, swept, False
    if subcommand == "restore":
        if ("--staged" in flags or any(not f.startswith("--") and "S" in f[1:].split("s", 1)[0]
                                       for f in flags)) and "--worktree" not in flags and (
                not short_flagged(flags, "W")):
            return None, False, False, False
        return (operands or WHOLE_TREE), False, False, alone and not flags
    if separated and subcommand == "checkout":
        return after, False, False, alone and not before
    if forced or "." in operands:
        return WHOLE_TREE, False, False, (
            alone and subcommand == "checkout" and not flags and operands[0] == ".")
    patched = "--patch" in flags or any(re.match(r"-(?!-)[^bB]*p", flag) for flag in flags)
    if subcommand == "checkout" and (operands or patched):
        source = operands and git_sees(["rev-parse", "--revs-only", operands[0]], place)
        return operands[bool(source):] or (WHOLE_TREE if patched else None), False, False, (
            alone and not source and not flags)
    return None, False, False, False


def tilde_expanded(word, place):
    def inside(path):
        reached = Path(os.path.normpath(path))
        return any(os.path.exists(folder) and os.path.samefile(folder, top)
                   for folder in (reached, *reached.parents))

    if not word.startswith("~") or not any(
            re.search(rf"(?<![^\s{{,}}])~(?:[{{,}}'\"\\]|{re.escape(word[1:2])})", masked(text))
            for text in CALL_TEXT["said"]):
        return [word]
    top = git_sees(["rev-parse", "--show-toplevel"], place).removesuffix("\n")
    said = spoken("\n".join(CALL_TEXT["said"]))
    if "(" in word or re.match(r"~(?:-|[+-]?\d+)(?![^/])", word) or ENV_CHANGE.search(said) or (
            "glob" in said.lower() and GLOB_CHAR.search(word)):
        return [top]
    spelled = os.path.expanduser(word)
    forms = (spelled, *bounded(re.sub(r"(?<![^/])\.[^/]*[*?[][^/]*", dotted, spelled)))
    return [path for form in forms for path in (form, *matches(form)) if inside(path)] or [word]


# @req+ REQ-36282702@AWulwIzGtu9G whwn3l
LOSING_VALUED = {"checkout-index": ("--prefix", "--stage"),
                 "read-tree": ("--prefix", "--index-output", "--exclude-per-directory"),
                 "reflog": ("--expire", "--expire-unreachable"), "update-ref": ("-m",)}
UNREAD_WORD = re.compile(r"[$`]|\{\}")
STASH = re.compile(r"(?:refs/)?stash(?:@.*)?")
STASH_NUMBER = re.compile(r"(?:(?:refs/)?stash@\{)?(\d+)\}?")
STASHED_IN_CALL = re.compile(
    r"\bgit\b[^;&|\n]*\sstash(?=\s*(?:$|[;&|)\n]|-|push\b|save\b))([^;&|\n]*)"
    r"(?=[\s\S]*\b(?:drop|clear|delete|expire|update-ref)\b)")
STASHES_UNTRACKED = re.compile(r"\s-(?:-i|-a|\w*[ua])")


def switched(flags, full, letter=""):
    on = False
    for name, _ in flags:
        if name.startswith("--"):
            if len(name) > 2 and full.startswith(name):
                on = True
            elif len(name) > 5 and f"--no-{full[2:]}".startswith(name):
                on = False
        elif letter and letter in re.split(r"[$`]", name)[0][1:]:
            on = True
    return on


def losing_call(words):
    if git_subcommand(words)[0]:
        return words
    for at, (tool, subcommand) in enumerate(itertools.pairwise(words)):
        if os.path.basename(tool) in WRITES_NOTHING:
            break
        if subcommand in LOSES and (os.path.basename(tool) == "git" or EXPANSION.search(tool)
                                    and subcommand not in ("rm", "mv")):
            return [*filter(ASSIGNMENT.match, words[:at]), "git", *words[at + 1:]]
    return words


def uncommitted(place, paths=(), *flags):
    return git_sees([*unfiltered(place), "status", "--porcelain", "--untracked-files=normal",
                     "--ignore-submodules=dirty", *flags, *(["--", *paths] if paths else [])],
                    place).splitlines()


def refuse_submodules(subcommand, rest, place):
    if source := recursion(subcommand, rest, place):
        top = git_sees(["rev-parse", "--show-cdup"], place).strip() or "."
        staged = git_reads(["ls-files", "--stage", "--", top], place)
        if staged is None or any(line.startswith("160000 ") for line in staged.splitlines()):
            deny(INTO_SUBMODULES.format(source=source))


def meeting(names):
    held = set(names)
    above = {str(folder) for name in held for folder in Path(name).parents}

    def meets(line):
        path = line[3:].strip('"').rstrip("/")
        return path in held or path in above or not held.isdisjoint(map(str, Path(path).parents))

    return meets


def shell_spelled(word, here):
    if word == "~+" or word.startswith("~+/"):
        word = here + word[2:]
    word = os.path.expanduser(word)
    return [word, *(path if os.path.isabs(word) else os.path.relpath(path, here)
                    for path in matches(os.path.join(here, word)))] if GLOB_CHAR.search(word) else [word]


def lost_to_rm(spelled, place):
    return [] if spelled == [] else [
        line for line in uncommitted(place, spelled and [*itertools.chain(*spelled)], "--untracked-files=no")
        if line[:2].strip(" D")]


def lost_to_mv(spelled, place, cwd):
    targets = None if spelled is None else [
        target for dest in (spelled or [[]])[-1]
        for target in ([os.path.join(dest, os.path.basename(os.path.normpath(source)))
                        for source in itertools.chain(*spelled[:-1] or spelled)]
                       if os.path.isdir(os.path.join(cwd, dest)) else [dest])
        if not os.path.isdir(os.path.join(cwd, target))]
    here, options, settings = place
    return [] if targets == [] else [
        line for line in uncommitted((here, [*options, "--literal-pathspecs"], settings), targets)
        if line[:2].strip(" D")]


def lost_to_checkout_index(spelled, flags, place):
    every = spelled is None or switched(flags, "--all", "a")
    if not (every or spelled):
        return []
    here, options, settings = place
    place = here, [*options, "--literal-pathspecs", "-c", "core.quotePath=false"], settings
    written = git_sees(["ls-files", "--full-name", "--", *itertools.chain(*[] if every else spelled)],
                       place).splitlines()
    prefix = dict(flags).get("--prefix", "")
    if UNREAD_WORD.search(prefix):
        return uncommitted(place)
    top = os.path.realpath(git_sees(["rev-parse", "--show-toplevel"], place).removesuffix("\n"))
    lead = os.path.realpath(os.path.join(top, prefix + "x"))[:-1]
    if not lead.startswith(top + "/"):
        return []
    meets = meeting(lead[len(top) + 1:] + name.strip('"') for name in written)
    return [line for line in uncommitted(place, (), "--no-renames", "--untracked-files=all")
            if line[1] != " " and meets(line)]


def lost_to_read_tree(trees, flags, place):
    if not trees:
        return []
    reset = switched(flags, "--reset")
    held = [git_reads(["ls-tree", "-r", "--name-only", "--full-tree", tree], place)
            for tree in trees[1:] or trees]
    apart = [git_reads(["diff-tree", "-r", "--name-only", *trees], place) if len(trees) == 2 else None]
    meets, moved = (None if None in listed else meeting(
        name.strip('"') for text in listed for name in text.splitlines()) for listed in (held, apart))
    return [line for line in uncommitted(place, (), "--no-renames", f"--untracked-files={'all' if reset else 'no'}")
            if (not meets or meets(line) if line[:2] in UNTRACKED
                else (reset or len(trees) == 1 and line[0] != " ") and (not moved or moved(line)))]


def lost_to_worktree_removal(spelled, place, cwd):
    held = re.findall("(?m)^worktree (.*)", git_sees(["worktree", "list", "--porcelain"], place))

    def named(path, name):
        ending = [other for other in held if other.endswith("/" + name.rstrip("/"))]
        return ending == [path] if len(ending) == 1 else (
            os.path.realpath(path) == os.path.realpath(os.path.join(cwd, name)))

    return [line for path in held[1:] if os.path.isdir(path) and (
        spelled is None or any(named(path, name) for name in itertools.chain(*spelled)))
            for line in uncommitted((path, [], {}))]


def head_holds(commit, parents, place):
    for version, base in ((commit, parents[0]), *zip(parents[1:], (parents[0], None))):
        changed = git_reads(["diff-tree", "-r", "--name-only", base, version] if base else
                            ["ls-tree", "-r", "--name-only", "--full-tree", version], place)
        differing = git_reads(["diff-tree", "-r", "--name-only", "HEAD", version], place)
        if None in (changed, differing) or {*changed.splitlines()} & {*differing.splitlines()}:
            return False
    return True


def deletes_stash(subcommand, verb, flags, operands, piped_in):
    if subcommand == "stash":
        return verb in ("drop", "clear")
    named = piped_in or any(STASH.fullmatch(word) or UNREAD_WORD.search(word) for word in (
        operands[:1] if subcommand == "update-ref" else operands[1:]))
    if subcommand == "update-ref":
        return named and (piped_in or switched(flags, "--delete", "d")
                          or bool(operands[1:]) and {*operands[1]} == {"0"})
    return subcommand == "reflog" and not switched(flags, "--dry-run", "n") and (
        verb == "delete" and named or verb in ("expire", "drop") and (named or switched(flags, "--all")))


def stashes_lost(words, verb, flags, operands, unread, place):
    if not git_sees(["for-each-ref", "refs/stash"], place):
        return []
    held = [line.split("\t", 2) for line in (git_sees(
        ["log", "-g", "--no-show-signature", "--format=%H%x09%P%x09%gs", "refs/stash", "--"], place)
        or git_subcommand(words)[0] != "reflog" and git_sees(
            ["log", "-1", "--no-show-signature", "--format=%H%x09%P%x09%s", "refs/stash", "--"], place)
        or "").splitlines()]
    doomed = every = range(len(held))
    if not unread and (verb == "delete" or git_subcommand(words)[0] == "stash" and verb == "drop"):
        kept, doomed = [*every], []
        for spec in filter(STASH.fullmatch, operands[1:]) if verb == "delete" else operands[1:] or ["0"]:
            number = STASH_NUMBER.fullmatch(spec)
            if not number:
                doomed = every
                break
            if int(number[1]) < len(kept):
                doomed.append(kept.pop(int(number[1])))
    if not unread and verb == "expire" and not config_named(words):
        verdicts = [line for line in (git_reads(
            ["reflog", "expire", "--dry-run", "--verbose", *(
                f"{name}={value}" for name, value in flags if name in LOSING_VALUED["reflog"]),
             "refs/stash"], place) or "").splitlines()
            if line.startswith(("prune ", "would prune ", "keep "))]
        if len(verdicts) == len(held):
            doomed = [at for at, line in zip(reversed(every), verdicts) if not line.startswith("keep ")]
    return [f"stash@{{{at}}}: {held[at][2]}" for at in sorted(doomed)
            if not head_holds(held[at][0], held[at][1].split(), place)]


def stashed_in_call(place):
    pushed = [found[1] for text in CALL_TEXT["said"] for found in STASHED_IN_CALL.finditer(spoken(text))]
    return pushed and uncommitted(place, (), "--untracked-files=" + (
        "normal" if any(map(STASHES_UNTRACKED.search, pushed)) else "no"))


def refuse_losing(lost, refusal=DISCARDS_WORK):
    if lost:
        deny(refusal.format(listing="\n".join(f"  {line}" for line in lost)))


def refuse_losing_work(words, here):
    run = losing_call(words)
    subcommand, rest = git_subcommand(run)
    if subcommand not in LOSES:
        return
    ended = rest.index("--") if "--" in rest else len(rest)
    flags, operands = options(rest[:ended], LOSING_VALUED.get(subcommand, ()))
    operands += rest[ended + 1:]
    verb = "".join(rest[:1])
    if UNREAD_WORD.search(verb):
        verb = {"stash": "clear", "reflog": "drop", "worktree": "remove"}.get(subcommand)
    piped_in = any(map(STDIN_ARGUMENTS.search, words)) or switched(flags, "--stdin")
    spelled_out, dry = switched(flags, "--force", "f"), switched(flags, "--dry-run", "n")
    forced = spelled_out or any(re.match(r"(?:-[\w-]*)?[$`]", word) for word in rest[:ended])
    deleting = deletes_stash(subcommand, verb, flags, operands, piped_in)
    if not deleting and not {
            "rm": forced and not dry and not switched(flags, "--cached"),
            "mv": forced and not dry,
            "checkout-index": forced and not switched(flags, "--temp") and ("--stage", "all") not in flags,
            "read-tree": not dry and switched(flags, "", "u") and (
                switched(flags, "--reset") or switched(flags, "", "m")),
            "worktree": forced and verb == "remove"}.get(subcommand):
        return
    place = located(run, here)
    git_sees(["rev-parse", "--git-dir"], place)
    operands = operands[subcommand == "worktree":]
    if not (deleting or spelled_out or subcommand == "read-tree"):
        aimed = subcommand != "mv" or not any(map(UNREAD_WORD.search, operands[-1:]))
        operands, piped_in = [word for word in operands if aimed and not UNREAD_WORD.search(word)], False
    unread = piped_in or any(map(UNREAD_WORD.search, operands))
    if deleting:
        refuse_losing(stashed_in_call(place))
        refuse_losing(stashes_lost(run, verb, flags, operands, unread or any(
            UNREAD_WORD.search(value) for _, value in flags), place), DELETES_STASH)
        return
    if subcommand == "read-tree":
        refuse_submodules(subcommand, rest, place)
        refuse_losing(lost_to_read_tree(
            ["$"] if unread or any(word.startswith("-") for word in operands) else operands, flags, place))
        return
    cwd = functools.reduce(os.path.join, [
        value for flag, value in itertools.pairwise(place[1]) if flag == "-C"], here)
    spelled = [shell_spelled(word, here) for word in operands]
    if unread or any(name.startswith("~") for names in spelled for name in names) or (
            CALL["changes_environment"] and any(word.startswith("~") for word in operands)) or (
            any(map(GLOB_CHAR.search, operands))
            and "glob" in spoken("\n".join(CALL_TEXT["said"])).lower()):
        spelled = None
    refuse_losing(lost_to_rm(spelled, place) if subcommand == "rm"
                  else lost_to_mv(spelled, place, cwd) if subcommand == "mv"
                  else lost_to_worktree_removal(spelled, place, cwd) if subcommand == "worktree"
                  else lost_to_checkout_index(spelled, flags, place))
# @req- whwn3l


def refuse_discarding_work(words, here):
    # @req+ REQ-36282702@AWulwIzGtu9G uivqls
    subcommand, rest = git_subcommand(words)
    if subcommand not in RESTORES:
        refuse_losing_work(words, here)
        return
    place = located(words, here)
    git_sees(["rev-parse", "--git-dir"], place)
    if subcommand == "clean" and (config_named(words) or git_reads(
            ["config", "--type=bool", "--default", "true", "--get", "clean.requireForce"],
            place) != "true\n"):
        rest = ["-f", *rest]
    written = rest
    rest = [here + alt[2:] if alt == "~+" or alt.startswith("~+/") else alt
            for word in rest for alt in bounded(word)]
    if found := next(filter(expands, rest), None):
        deny(UNREADABLE.format(what="the braces of " + found))
    unread = any(map(STDIN_ARGUMENTS.search, words)) or any(
        "$" in word or "`" in word for word in rest)
    alone, tilded = (
        all(text.split() == words and re.fullmatch(rf"git (?:[\w ./=:@+,%-]|{tilde})*", text)
            for text in CALL_TEXT["said"]) and not any("~" in word for word in words[:len(words) - len(written)])
        for tilde in (r"~\+(?![^\s/])", r"(?<= )~(?!\+?\d|-)" if subcommand == "clean" else "(?<= )~"))
    sayings = []
    for told, exact in (([rest, written], alone), (
            [[path for word in rest for path in tilde_expanded(word, place)]], tilded)):
        if subcommand in ("clean", "restore"):
            told += [[word if word.startswith("-") else "-" for word in said[:said.index("--")]]
                     + said[said.index("--"):] for said in told if "--" in said[:-1]]
        sayings += [(tuple(said), exact) for said in told]
    if any(GLOB_CHAR.search(word) and "{}" not in word for word in rest):
        globbed = [shell_spelled(word, here) for word in rest]
        sayings.append((tuple(itertools.chain(*globbed)), False))
        if subcommand == "clean" and "glob" in spoken("\n".join(CALL_TEXT["said"])).lower():
            sayings.append((tuple(itertools.chain(*(
                names[bool(GLOB_CHAR.search(word)):] for word, names in zip(rest, globbed)))), False))
    readings = [reading for said, exact in dict.fromkeys(sayings)
                if (reading := discarded(subcommand, said, place, unread, exact))[0] is not None]
    if not readings:
        return
    if found := next((word for word in rest if "{}" in word), None):
        deny(UNREADABLE.format(what="the {} in " + found))
    refuse_submodules(subcommand, rest, place)
    for paths, sweeps_untracked, swept, from_index in readings:
        swept = swept or UNTRACKED_ONLY
        refuse_losing([line for line in uncommitted(place, paths, *["--ignored"] * ("!!" in swept))
                       if (line[:2] in swept) == sweeps_untracked
                       and not (from_index and line[1] == " ")])
    # @req- uivqls


# @req+ REQ-74982341@IIwAqzZV1bP3 sfvms7
MAKES_BRANCH = ("-b", "-B", "-c", "-C", "--create", "--force-create", "--orphan")


def run_in_order(text, cwd, sure=True):
    joins = []
    pipelines = scan(AMP_REDIRECT.sub(" ", flatten(unescaped(text))), joins)
    for pipeline, heres, before in zip(pipelines, cwds(pipelines, joins, cwd), [";", *joins]):
        for (at, part), here in itertools.product(enumerate(pipeline), heres):
            words, certain = argv(heading(part))[0], sure and before != "||"
            said = part.lstrip()
            if not (COMPOUND.match(masked(heading(part))).end() or said.startswith("(") and re.match(
                    r"\s*(?:\d*[<>]|\Z)", said[len(groups(said)[0]) + 2:])):
                yield words, here, certain
            for script in (*scripts_within(words, here), *nested(part), *printf_scripts(pipeline, at), *(
                    piped((), pipeline, at) if reads_script(invoked(words)) else ())):
                yield from run_in_order(script, here, certain)


def switches_to(subcommand, rest, place, before):
    if subcommand == "symbolic-ref":
        named = options(rest, ("-m",))[1]
        return {named[1].removeprefix("refs/heads/")} if named[:1] == ["HEAD"] and named[1:] else None
    flags, operands = options(rest, (*MAKES_BRANCH, "--conflict"))
    if made := next((flag for flag in flags if flag[0] in MAKES_BRANCH), None):
        return {"" if made[0] not in ("-B", "-C", "--force-create") and UNREAD_WORD.search(made[1]) else made[1]}
    if "--" in rest[:-1] or len(operands) > 1 or flagged(flags, "-p", "--patch"):
        return None
    if flagged(flags, "-d", "--detach"):
        return {""}
    if not operands:
        return None
    name = operands[0]
    if before and name in ("-", "@{-1}"):
        return before
    if re.fullmatch(r"-|@\{-\d+\}", name):
        return {(git_reads(["rev-parse", "--abbrev-ref", "@{-1}" if name == "-" else name], place) or "").strip()}
    if flagged(flags, "-t", "--track"):
        return {name.partition("/")[2]}
    if subcommand == "switch" or UNREAD_WORD.search(name) or any(
            named_object(f"refs/{kind}/{name}", place) for kind in ("heads", "remotes/origin")):
        return {name}
    return {""} if commit_of(name, place) else None


@functools.cache
def branches_along(text, cwd, home, current):
    assigned = assignments(scan(AMP_REDIRECT.sub(" ", flatten(unescaped(text)))))
    before, now, along = set(), {current}, []
    for said, there, sure in run_in_order(text, cwd):
        along.append((said, there, [spelled for name in now for spelled in [*resolved(name, assigned)] or [name]]))
        subcommand, rest = git_subcommand(said)
        if there and subcommand in ("checkout", "switch", "symbolic-ref"):
            place = located(said, there)
            if git_reads(["rev-parse", "--absolute-git-dir"], place) == home and (
                    target := switches_to(subcommand, rest, place, before)):
                before, now = now, target if sure else now | target
    return along


def left_on(branch, current, words, here, place):
    home = git_sees(["rev-parse", "--absolute-git-dir"], place)
    for names in [names for text, cwd in CALL_TEXT["run"]
                  for said, there, names in branches_along(text, cwd, home, current)
                  if said == words and there == here]:
        if branch in names:
            return True
        if any(map(UNREAD_WORD.search, names)):
            deny(UNREADABLE.format(what="which branch the call switches to before it commits"))
# @req- sfvms7


def refuse_commit_on_default(words, here):
    # @req+ REQ-74982341@IIwAqzZV1bP3 zm6qoo
    subcommand, rest = git_subcommand(words)
    if subcommand != "commit" and (subcommand not in NO_COMMIT or next(
            (w for w in reversed(rest) if w in NO_COMMIT[subcommand]
             or w in ("--commit", "--no-squash", "--ff", "--no-ff")), None)
            in NO_COMMIT[subcommand]):
        return
    place = located(words, here)
    named = []
    if subcommand == "rebase":
        operands = options(rest, REBASE_VALUED)[1]
        named = operands[:1] if "--root" in rest else operands[1:2]
        if any("$" in word or "`" in word for word in named):
            deny(UNREADABLE.format(what=f"which branch git rebase {named[0]} rewrites"))
    branch = named[0] if named else git_sees(["branch", "--show-current"], place).strip()
    default = git_reads(["symbolic-ref", "--short", "refs/remotes/origin/HEAD"], place)
    if default is None:
        deny(NO_DEFAULT)
    held = default.strip().removeprefix("origin/")
    if not named and (subcommand not in ("pull", "rebase") or git_reads(
            ["rev-list", "-1", f"refs/remotes/origin/{held}..refs/heads/{held}"], place)) and (
            left_on(held, branch, words, here, place)):
        branch = held
    if default.strip() == f"origin/{branch}":
        deny(ON_DEFAULT.format(branch=branch) + (
            LEVEL_WITH_DEFAULT.format(branch=branch) if subcommand in ("pull", "rebase", "merge")
            else ""))
    # @req- zm6qoo


def flagged(flags, *spelled):
    named = [name for name, _ in flags]
    return any(name in spelled or len(name) > 2 and name.startswith("--") and any(
        full.startswith(name) for full in spelled) for name in named) or any(
        short_flagged(named, full[1]) for full in spelled if len(full) == 2)


def head_branch(place):
    return git_sees(["branch", "--show-current"], place).strip()


def named_object(target, place):
    return target and "$" not in target and "`" not in target and (git_reads(
        ["rev-parse", "--verify", "-q", target], place) or "").strip()


def commit_of(target, place):
    named = named_object(target, place)
    return named and (git_reads(
        ["rev-parse", "--verify", "-q", f"{named}^{{commit}}"], place) or "").strip()


def fetched(remotes, specs, flags, place):
    moves = []
    for remote in [member for named in remotes for member in [named, *(git_reads(
            ["config", "--get-all", f"remotes.{named}"], place) or "").split()]]:
        for spec in specs or (git_reads(["config", "--get-all", f"remote.{remote}.fetch"],
                                        place) or "").split():
            src, _, dst = spec.partition(":")
            name = dst.removeprefix("refs/").removeprefix("heads/")
            if name and (remote != "origin" or src.startswith("+")
                         or flagged(flags, "-f", "--force")
                         or src.removeprefix("refs/heads/") != name):
                moves.append((name, None))
    return moves


def pushes_here(remote, place):
    if remote in (None, "origin"):
        return False
    if remote == "." or "$" in remote or "`" in remote:
        return True
    url = (git_reads(["remote", "get-url", "--push", remote], place) or remote).strip()
    filed = url.lower().startswith("file:")
    if not filed and ("://" in url or ":" in url.split("/", 1)[0]):
        return False
    path = unquote(urlsplit(url).path) if filed else os.path.expanduser(url)
    common = ["rev-parse", "--path-format=absolute", "--git-common-dir"]
    there = git_reads(["-C", path, *common], place)
    return there is not None and there == git_reads(common, place)


def landings(subcommand, rest, place):
    # @req+ REQ-76235768@1l5tlNlByWT6 amejii
    if subcommand == "update-ref":
        flags, operands = options(rest, ("-m",))
        ref = operands[0] if operands else ""
        if ref == "HEAD" and not flagged(flags, "--no-deref"):
            ref = "refs/heads/" + head_branch(place)
        if flagged(flags, "-d", "--delete") or not ref.startswith("refs/heads/") and (
                "$" not in ref and "`" not in ref) or (
                operands[1:] and len(operands[1]) in (40, 64) and set(operands[1]) == {"0"}):
            return []
        return [(ref.removeprefix("refs/heads/"), operands[1] if operands[1:] else None)]
    if subcommand == "symbolic-ref":
        flags, operands = options(rest, ("-m",))
        return [(operands[0].removeprefix("refs/heads/"), None)] if len(operands) == 2 and (
            operands[0].startswith("refs/heads/")) else []
    if subcommand == "branch":
        flags, operands = options(rest, ("-u", "--set-upstream-to"))
        if not operands or flagged(flags, *BRANCH_KEEPS):
            return []
        if flagged(flags, "-m", "-M", "--move", "-c", "-C", "--copy"):
            return [(operands[-1], operands[0] if operands[1:] else "HEAD")]
        return [(operands[0], operands[1] if operands[1:] else "HEAD")]
    if subcommand in ("checkout", "switch", "worktree"):
        if subcommand == "worktree":
            if rest[:1] != ["add"]:
                return []
            rest = rest[1:]
        flags, operands = options(rest, ("-b", "-B", "-c", "-C", "--create", "--force-create",
                                         "--orphan", "--reason"))
        start = operands[1 if subcommand == "worktree" else 0:][:1] or ["HEAD"]
        named = [(value, start[0]) for name, value in flags
                 if name in ("-b", "-B", "--create", "--force-create")
                 or subcommand == "switch" and name in ("-c", "-C")]
        if named or not operands:
            return named
        if subcommand != "worktree":
            return [(operands[0].removeprefix("refs/remotes/").partition("/")[2],
                     operands[0])] if flagged(flags, "-t", "--track") else []
        basename = os.path.basename(operands[0].rstrip("/"))
        return [(basename, "HEAD")] if len(operands) == 1 and not flagged(
            flags, "-d", "--detach", "--orphan") and git_reads(
            ["show-ref", "--verify", "-q", f"refs/heads/{basename}"], place) is None else []
    if subcommand == "fast-import":
        return [("*", None)]
    if subcommand == "filter-branch":
        flags, operands = options(rest, FILTER_VALUES)
        if any(name not in (*FILTER_VALUES, "-f", "--force", "--prune-empty", "--tags", "--")
               for name, _ in flags):
            return [("*", None)]
        revisions = [part or "HEAD" for operand in operands
                     for part in (operand.split("...") if "..." in operand
                                  else operand.split("..")[-1:])
                     if not part.startswith("^")]
        return [((git_reads(["rev-parse", "--symbolic-full-name", name], place) or name)
                 .strip().removeprefix("refs/heads/"), None)
                for name in revisions or ([] if flagged(flags, "--tags") else ["HEAD"])] + [
            move for name, value in flags if name == "--state-branch"
            for move in landings("update-ref", [value], place)]
    if subcommand == "remote":
        flags, operands = options(rest, ())
        if operands[:1] == ["add"]:
            return [("*", None)] if flagged(flags, "-f", "--fetch") and flagged(
                [flag for flag in flags if flag[1] != "push"], "--mirror") else []
        if operands[:1] != ["update"]:
            return []
        known = (git_reads(["remote"], place) or "").split()
        remotes = [remote for name in operands[1:] or known
                   for remote in ((git_reads(["config", "--get-all", f"remotes.{name}"], place)
                                   or "").split() or ([name] if name in known else known
                                                      if name == "default" else []))]
        return fetched(remotes, [], flags, place)
    if subcommand in ("fetch", "push"):
        flags, operands = options([word for word in rest if word not in SUBMODULE_FLAGS],
                                  FETCH_VALUED)
        if subcommand == "fetch":
            every = not operands or flagged(flags, "--all", "--multiple")
            remotes = (git_reads(["remote"], place) or "").split() if every else operands[:1]
            refmaps = [value for name, value in flags if name == "--refmap"]
            return fetched(remotes, [*operands[1:], *refmaps] if operands[1:] and not every
                           else [], flags, place)
        remote = operands[0] if operands else next(
            (value for name, value in flags if name == "--repo"), None)
        if not pushes_here(remote, place):
            return []
        return [(dst.removeprefix("refs/").removeprefix("heads/"), src.removeprefix("+"))
                for src, _, dst in (spec.partition(":") for spec in operands[1:])
                if dst and src.removeprefix("+")]
    current = head_branch(place)
    flags, operands = options(rest, MERGE_VALUED)
    if subcommand == "reset":
        after = rest[rest.index("--") + 1:] if "--" in rest else []
        if after or len(operands) != 1 or flagged(flags, "-p", "--patch"):
            return []
        if "$" in operands[0] or "`" in operands[0]:
            return [(current, None)]
        return [(current, operands[0])] if named_object(operands[0], place) else []
    refspecs = fetched((git_reads(["remote"], place) or "").split() if not operands
                       else operands[:1], operands[1:], flags, place
                       ) if subcommand == "pull" else []
    fast = next((name for name, _ in reversed(flags)
                 if name in ("--ff", "--no-ff", "--ff-only")), None)
    if fast == "--no-ff" or flagged(flags, "--abort", "--quit", "--continue", "--dry-run",
                                    "--squash"):
        return refspecs
    if subcommand == "merge":
        return [(current, operands[0] if len(operands) == 1
                 else "@{upstream}" if not operands else None)]
    origin = git_reads(["symbolic-ref", "--short", "refs/remotes/origin/HEAD"], place)
    pulled = f"origin/{operands[1]}" if operands[1:] else (
        git_reads(["rev-parse", "--abbrev-ref", "@{upstream}"], place) or "").strip()
    return refspecs + ([] if operands[:1] in ([], ["origin"]) and len(operands) <= 2 and origin
                       and pulled == origin.strip() else [(current, None)])
    # @req- amejii


BRANCH_KEEPS = ("-d", "-D", "--delete", "-l", "--list", "-u", "--set-upstream-to",
                "--unset-upstream", "--edit-description", "--contains", "--no-contains",
                "--merged", "--no-merged", "--points-at", "--show-current")

MOVERS = ("update-ref", "symbolic-ref", "branch", "checkout", "switch", "worktree", "fetch",
          "push", "reset", "merge", "pull", "fast-import", "filter-branch", "remote")
FILTER_SCRIPTS = ("--setup", "--env-filter", "--tree-filter", "--index-filter",
                  "--parent-filter", "--msg-filter", "--commit-filter", "--tag-name-filter")
FILTER_VALUES = (*FILTER_SCRIPTS, "--subdirectory-filter", "--original", "-d", "--state-branch")


def refuse_moving_default(words, here):
    # @req+ REQ-76235768@1l5tlNlByWT6 nahqvl
    subcommand, rest = git_subcommand(words)
    if subcommand not in MOVERS:
        return
    place = located(words, here)
    moves = landings(subcommand, rest, place)
    if not moves:
        return
    what = shlex.join(["git", subcommand, *rest])
    default = git_reads(["symbolic-ref", "--short", "refs/remotes/origin/HEAD"], place)
    if default is None:
        deny(UNNAMED_DEFAULT.format(what=what))
    branch = default.strip().removeprefix("origin/")
    stands = git_reads(["rev-parse", "--verify", "-q", f"refs/heads/{branch}"], place)
    for name, target in moves:
        if "@{" in name:
            name = (git_reads(["check-ref-format", "--branch", name], place) or "*").strip()
        if "$" not in name and "`" not in name and not fnmatch.fnmatchcase(branch, name):
            continue
        commit = commit_of(target, place)
        if not commit or git_reads(["merge-base", "--is-ancestor", commit,
                                    "refs/remotes/origin/HEAD"], place) is None or (
                stands and git_reads(["merge-base", "--is-ancestor", stands.strip(),
                                      commit], place) is None):
            deny(MOVES_DEFAULT.format(what=what, branch=branch))
    # @req- nahqvl


def local_relative(url):
    return bool(url) and "://" not in url and ":" not in url.split("/", 1)[0] and not (
        os.path.isabs(url) or url.startswith("~"))


# @req> REQ-14590906@7HafgqX9CF9- efqhzh
def origin_default(what, place, persisted=False):
    if persisted:
        here, options, settings = place
        place = (here, [word for at, word in enumerate(options)
                        if word != "-c" and (not at or options[at - 1] != "-c")],
                 {name: value for name, value in settings.items() if name in READ_ENV})
    urls = [url for args in (["--push", "--all"], ["--all"])[:1 + persisted]
            for url in (git_reads(["remote", "get-url", *args, "origin"], place) or "").splitlines()]
    if any(local_relative(url) for url in urls):
        top = git_reads(["rev-parse", "--show-toplevel"], place)
        urls = [os.path.join(top.strip() if top else place[0], url) if local_relative(url) else url
                for url in urls]
    branches = []
    for url in urls or [""]:
        said = url and git_reads(["-c", "protocol.ext.allow=never", "ls-remote", "--symref", "--",
                                  url, "HEAD"], ("/", [], {"GIT_TERMINAL_PROMPT": "0"}),
                                 ORIGIN_QUERY_SECONDS)
        found = re.search(r"^ref: refs/heads/(\S+)\tHEAD$", said or "", re.MULTILINE)
        if not found:
            deny(ORIGIN_SILENT.format(what=what))
        branches.append(found.group(1))
    return branches


# @req> REQ-75564975@kR-BIGM3krAM owo62a
def refuse_moving_origin_head(words, here):
    subcommand, rest = git_subcommand(words)
    what = " ".join(words)
    if subcommand and any(":" in word and word.rpartition(":")[2].endswith("remotes/origin/HEAD")
                          for word in words):
        deny(MOVES_ORIGIN_HEAD.format(what=what))
    if subcommand not in ("remote", "symbolic-ref", "update-ref", "branch"):
        return
    flags, operands = options(rest, ("-m",))
    named = [name for name, _ in flags]

    def given(*spelled):
        return any(name in spelled or len(name) > 2 and any(
            full.startswith(name) for full in spelled) for name in named) or any(
            short_flagged(named, full[1]) for full in spelled if len(full) == 2)

    if subcommand == "branch":
        if given("-r", "--remotes") and given("-d", "-D", "--delete") and any(
                word.endswith("origin/HEAD") for word in operands):
            deny(MOVES_ORIGIN_HEAD.format(what=what))
        return
    if subcommand == "update-ref":
        if given("--stdin") or not operands or any(
                word.endswith("refs/remotes/origin/HEAD") for word in operands):
            deny(MOVES_ORIGIN_HEAD.format(what=what))
        return
    if subcommand == "symbolic-ref":
        if operands[:1] != ["refs/remotes/origin/HEAD"]:
            return
        if given("-d", "--delete") or len(operands) > 1 and {operands[1]} != {
                "refs/remotes/origin/" + branch
                for branch in origin_default(what, located(words, here), persisted=True)}:
            deny(MOVES_ORIGIN_HEAD.format(what=what))
        return
    verb, *args = operands or [""]
    if args[:1] != ["origin"]:
        return
    if verb in ("remove", "rm", "rename"):
        deny(MOVES_ORIGIN_HEAD.format(what=what))
    if verb != "set-head" or given("-a", "--auto"):
        return
    if given("-d", "--delete") or len(args) > 1 and {args[1]} != set(origin_default(
            what, located(words, here), persisted=True)):
        deny(MOVES_ORIGIN_HEAD.format(what=what))


# @req> REQ-75564975@kR-BIGM3krAM 2ospre
def writes_origin_head(said, plain, here, pattern=ORIGIN_HEAD_FILE):
    if ">" not in said and (plain == "git" and not OUTPUT_FLAG.search(said)
                            and "-o" not in tokens_of(said) or READ.search(said)) or only_lists(said):
        return False
    paths = [os.path.normpath(os.path.join(here, os.path.expanduser(alt.lstrip("<>&|0123456789"))))
             for word in tokens_of(said) for alt in bounded(word)]
    if pattern.search(flatten(said)) or any(map(pattern.search, paths)):
        return not reads_behind(said, pattern)
    if not any(set("*?[") & set(path) for path in paths):
        return False
    common = git_reads(["rev-parse", "--path-format=absolute", "--git-common-dir"], (here, [], {}))
    targets = [os.path.join(os.path.realpath(common.strip()), name)
               for name in ("refs/remotes/origin/HEAD", "packed-refs")] if common else []
    return any(fnmatch.fnmatchcase(target, os.path.realpath(path))
               for target in targets for path in paths) and not reads_behind(said, pattern)


# @req> REQ-75564975@kR-BIGM3krAM 4jtv5p
# @req> REQ-30003727@hxeWJAbWlac7 bshah5
def reads_behind(said, pattern):
    hidden = masked(said)
    lead = LEADING.match(hidden, COMPOUND.match(hidden).end()).end()
    return lead and not pattern.search(flatten(said[:lead])) and inert(said) and all(
        map(inert_text, CALL_TEXT["said"]))


# @req+ REQ-75564975@kR-BIGM3krAM 3ijgew
# @req+ REQ-30003727@hxeWJAbWlac7 q4l5au
@functools.cache
def inert_text(text):
    return PLAIN.fullmatch(text) and not STDIN_ARGUMENTS.search(text) and all(
        inert(part) for pipeline in scan(text) for part in pipeline)
# @req- q4l5au
# @req- 3ijgew


def inert(part):
    said = heading(part)
    hidden = masked(said)
    if header := FOR_HEADER.fullmatch(hidden):
        return header[1].islower()
    lead = LEADING.match(hidden, COMPOUND.match(hidden).end()).end()
    if ")" in hidden[:lead]:
        return False
    led = said[lead:]
    if found := READ.search(led):
        return found[1] not in ("less", "file", "tree", "rg", "reqctl", "printf")
    words = argv(led)[0]
    if "read" in words[:1]:
        return all(word.startswith("-") or word.islower() for word in words[1:])
    return TEST.match(led) or not words or words[0] in (
        "true", "false", ":", "break", "continue", "done", "fi", "esac", "}") or (
        words[1:2] and words[0] == "git" and words[1] in ("show", "log", "diff", "rev-parse", "for-each-ref")
        and not any("$" in word or GLOB_CHAR.search(word)
                    or word.startswith("--o") and "--output".startswith(word.partition("=")[0]) for word in words))


def opens_pull_request(called, here):
    rest = called[1:] if called[:1] == ["gh"] else []
    while rest[:1] and rest[0].startswith("-"):
        rest = rest[2:] if rest[0] in ("-R", "--repo") else rest[1:]
    if rest[:2] in (["pr", "create"], ["pr", "new"]):
        return True
    if rest[:1] != ["api"]:
        return False
    method, endpoint, _ = gh_api_request(rest[1:], here)
    parts = api_path(endpoint)
    return (len(parts) == 4 and parts[0] == "repos" and parts[3] == "pulls"
            and (method == "POST" or "$" in method or "`" in method))


def refuse_unpassed_opening(what, here):
    place = (here, [], {})
    changed = git_reads(["diff", "--no-ext-diff", "--no-renames", "--no-relative",
                         "--ignore-submodules=none", "--name-only", "-z",
                         "refs/remotes/origin/HEAD...HEAD"], place) if here else None
    if changed is None:
        deny(PASS_UNCOMPARED.format(what=what))
    if any(name and not name.startswith(CORPUS_ROOT_NAME + "/") for name in changed.split("\0")):
        head, top = git_sees(["rev-parse", "HEAD", "--show-toplevel"], place).splitlines()
        if fault := pass_fault(Path(top, PASS_RECORD_PATH), head):
            deny(PASS_UNRECORDED.format(what=what, fault=fault, head=head))


# @req> REQ-62315271@1tyDGuqT4pyh u35e3h
def pass_fault(record, head):
    try:
        held = json.loads(record.read_text())
    except FileNotFoundError:
        return f"no pass record exists at {PASS_RECORD_PATH}"
    except (OSError, ValueError):
        held = None
    if not isinstance(held, dict):
        return f"{PASS_RECORD_PATH} does not read as a JSON object"
    named = held.get("commit")
    if named != head:
        return (f"{PASS_RECORD_PATH} names {named}, not HEAD" if isinstance(named, str) and named
                else f"{PASS_RECORD_PATH} names no commit")


def names_pass_record(word, here):
    return any(PASS_RECORD.search(form) for alt in bounded(os.path.expanduser(word))
               for path in [os.path.normpath(os.path.join(here, alt))]
               for form in (alt, path, *(matches(path) if os.path.isabs(path) and GLOB_CHAR.search(alt)
                                         else ())))


def writes_pass_record(said, words, here, stdin):
    called = invoked(words)
    named = [word for found in REDIRECT_TARGET.finditer(masked(said))
             for word in tokens_of(said[found.start(1):found.end(1)])]
    texts = []
    if not (only_reads(called) or called[:1] == ["rm"] and not invoked(words[:len(words) - len(called)])):
        named += tokens_of(said)
        texts = [flatten(said), *(stdin if called and runner(called[0]) in RUNNERS else ())]
    return any(map(PASS_RECORD.search, texts)) or any(names_pass_record(word, here) for word in named)


# @req> REQ-30003727@hxeWJAbWlac7 zejfbq
def writes_origin_refs(words, here):
    subcommand, rest = git_subcommand(words)
    if subcommand is None:
        return False
    flags, operands = options([word for word in rest if word not in SUBMODULE_FLAGS], {
        "fetch": FETCH_VALUED, "push": FETCH_VALUED, "pull": (*FETCH_VALUED, *MERGE_VALUED),
        "filter-branch": FILTER_VALUES, "branch": ()}.get(subcommand, ("-m",)))
    place = located(words, here)

    def into_origin(spec, suffixed=False):
        dst = spec.rpartition(":")[2].removeprefix("+")
        stem = dst.removeprefix("refs/").partition("*")[0]
        return ":" in spec and ("remotes/origin/".startswith(stem) or stem.startswith(
            "remotes/origin/") or suffixed and dst.startswith("origin/"))

    def configured(remotes, specs):
        return [spec for named in remotes if named != "origin"
                for remote in [named, *(git_reads(["config", "--get-all", f"remotes.{named}"],
                                                  place) or "").split()] if remote != "origin"
                for spec in (*specs, *(git_reads(["config", "--get-all", f"remote.{remote}.fetch"],
                                                 place) or "").split())]

    if subcommand in ("fetch", "pull"):
        branch = head_branch(place)
        every = flagged(flags, "--all") or subcommand == "fetch" and flagged(flags, "--multiple")
        remotes = (operands or (git_reads(["remote"], place) or "").split()) if every else (
            operands[:1] or [(branch and git_reads(["config", f"branch.{branch}.remote"], place)
                              or "origin").strip()])
        refmaps = [value for name, value in flags if name == "--refmap"]
        return any(map(into_origin, configured(
            remotes, [] if every else [*operands[1:], *refmaps])))
    if subcommand == "push":
        repo = next((value for name, value in flags if name == "--repo"), None)
        remote, named = (repo, operands) if repo else ((operands or [None])[0], operands[1:])
        return pushes_here(remote, place) and any(into_origin(spec, True) for spec in named)
    if any(map(into_origin, rest)):
        return True
    if subcommand == "update-ref":
        return any(word.startswith("refs/remotes/origin/") for word in operands)
    if subcommand == "symbolic-ref":
        return operands[:1] != ["refs/remotes/origin/HEAD"] and any(
            word.startswith("refs/remotes/origin/") for word in operands[:2])
    if subcommand == "branch":
        return flagged(flags, "-r", "--remotes") and flagged(
            flags, "-d", "-D", "--delete", "-m", "-M", "--move", "-c", "-C", "--copy") and any(
            word.startswith("origin/") for word in operands)
    if subcommand == "remote":
        if operands[:1] == ["add"]:
            return flagged(flags, "-f", "--fetch") and flagged(
                [flag for flag in flags if flag[1] != "push"], "--mirror")
        if operands[:1] == ["update"]:
            return any(map(into_origin, configured(
                operands[1:] or (git_reads(["remote"], place) or "").split(), [])))
        return operands[:1] == ["prune"] and "origin" in operands[1:]
    if subcommand == "filter-branch":
        revisions = [part for operand in operands for part in re.split(r"\.\.\.?", operand)
                     if part and not part.startswith("^")]
        return any(name == "--state-branch" and value.removeprefix("refs/").startswith(
            "remotes/origin/") for name, value in flags) or any(
            revision.startswith(("--remotes", "--glob")) or (git_reads(
                ["rev-parse", "--symbolic-full-name", revision], place) or "").strip().startswith(
                "refs/remotes/origin/") for revision in revisions)
    return False


# @req> REQ-60907337@VippyfXWAiv2 abs74f
def refuse_unresolved_remote(words, here):
    subcommand, rest = git_subcommand(words)
    if subcommand not in ("fetch", "pull"):
        return
    flags, operands = options([word for word in rest if word not in SUBMODULE_FLAGS],
                              (*FETCH_VALUED, *(MERGE_VALUED if subcommand == "pull" else ())))
    named = operands if flagged(flags, "--multiple") else operands[:1]
    if any(mark in word for word in named for mark in ("$", "`", "*", "?", "[", "<(", ">(")):
        deny(UNRESOLVED_REMOTE.format(what=" ".join(words)))


def repo_slug(url):
    return "/".join(url.strip().removesuffix("/").removesuffix(".git").lower()
                    .replace(":", "/").split("/")[-2:])


# @req> REQ-30013664@ijHTWP75cTcK 27lhbr
def guard_default(what, place, targets, slug=None):
    if not targets:
        return
    url = git_reads(["remote", "get-url", "origin"], place)
    named = slug and "$" not in slug and "`" not in slug and repo_slug(slug)
    held = url and repo_slug(url)
    if held and named and named not in (held, held.split("/")[-1]):
        return
    if url is None or None in targets:
        deny(UNRESOLVED_WRITE.format(what=what))
    for branch in origin_default(what, place):
        if any(not target or fnmatch.fnmatchcase(branch, target) for target in targets):
            deny(WRITES_DEFAULT.format(what=what, branch=branch))


def options(words, valued):
    found, operands, at = [], [], 0
    while at < len(words):
        word = words[at]
        name, eq, value = word.partition("=") if word.startswith("--") else (word, "", "")
        name = next((full for full in valued if len(name) > 2 and full.startswith("--")
                     and full.startswith(name)), name) if word.startswith("--") else name
        if word.startswith("-") and not word.startswith("--") and len(word) > 2:
            letter = next((i for i in range(1, len(word)) if "-" + word[i] in valued), None)
            name, value = ("-" + word[letter], word[letter + 1:]) if letter else (word, "")
            eq = "=" if value else ""
        if name in valued and not eq and at + 1 < len(words):
            value, at = words[at + 1], at + 1
        (found.append((name, value)) if word.startswith("-") and word != "-"
         else operands.append(word))
        at += 1
    return found, operands


# @req+ REQ-30013664@ijHTWP75cTcK nl3elr
def destination(spec, place):
    src, colon, dst = spec.removeprefix("+").partition(":")
    name = dst if colon else src
    if "$" in name or "`" in name:
        return None
    if name in ("HEAD", "@"):
        current = git_reads(["symbolic-ref", "--short", "-q", "HEAD"], place)
        return current.strip() if current else None
    if name.startswith(("refs/", "heads/")):
        stem = name.removeprefix("refs/")
        return stem.removeprefix("heads/") if stem.startswith("heads/") else False
    if not colon and git_reads(["show-ref", "--verify", "-q", f"refs/tags/{name}"], place) == "":
        return False
    return name


def refuse_push_to_default(words, here):
    subcommand, rest = git_subcommand(words)
    if subcommand != "push":
        return
    flags, operands = options(rest, PUSH_VALUED)
    named = [name for name, _ in flags]
    if short_flagged(named, "n") or any(len(name) > 2 and "--dry-run".startswith(name)
                                        for name in named):
        return
    place = located(words, here)
    remote = operands[0] if operands else next(
        (value for name, value in flags if name == "--repo"), "origin")
    origin = git_reads(["remote", "get-url", "--push", "origin"], place)
    if origin and remote != "origin" and "$" not in remote and "`" not in remote and repo_slug(
            git_reads(["remote", "get-url", "--push", remote], place) or remote) != repo_slug(origin):
        return
    configured = git_reads(["config", "--get-all", f"remote.{remote}.push"], place)
    if operands[1:]:
        targets = [destination(alt, place) for spec in operands[1:] for alt in bounded(spec)]
    elif flagged(flags, "--all", "--branches") or (
            git_reads(["config", "push.default"], place) or "").strip() == "matching":
        targets = ["*"]
    elif configured:
        targets = [destination(spec, place) for spec in configured.split()]
    elif "--tags" in named:
        targets = []
    else:
        upstream = git_reads(["rev-parse", "--abbrev-ref", "@{upstream}"], place)
        targets = [destination("HEAD", place),
                   *([upstream.strip().partition("/")[2]] if upstream else [])]
    guard_default(shlex.join(["git", "push", *rest]), place,
                  [target for target in targets if target is not False])
# @req- nl3elr


# @req> REQ-30013664@ijHTWP75cTcK p56sug
def api_targets(url, method, body, said):
    parts = api_path(url)
    if method != "GET" and any("$" in text or "`" in text for text in (
            url, method, *map(str, (body or {}).values()))):
        return None, [None]
    if parts == ["graphql"]:
        return None, [None] if body is None or None in body.values() or BRANCH_MUTATION.search(
            " ".join([said, *map(str, body.values())])) else []
    if parts[:1] != ["repos"] or len(parts) < 4:
        return None, []
    slug, rest = "/".join(parts[1:3]), parts[3:]

    def field(name):
        value = None if body is None else body.get(name, "")
        return None if value is None else str(value)
    targets = ([field("branch")] if rest[0] == "contents" and method in ("PUT", "DELETE")
               else ["/".join(rest[3:])] if rest[:3] == ["git", "refs", "heads"]
               and method in ("PATCH", "DELETE")
               else ["/".join(rest[1:-1])] if rest[0] == "branches" and rest[-1] == "rename"
               and method == "POST"
               else [field("base")] if rest == ["merges"] and method == "POST"
               else [field("branch")] if rest == ["merge-upstream"] and method == "POST"
               else [])
    return None if slug in ("{owner}/{repo}", ":owner/:repo") else slug, targets


def api_path(url):
    hosted = GITHUB_API.match(url)
    parts = unquote(urlsplit((hosted.group(1) or "") if hosted else url).path).strip("/").split("/")
    if parts[:1] == ["repositories"] and len(parts) > 2:
        return ["repos", "{owner}", "{repo}", *parts[2:]]
    return parts


def gh_api_request(words, here):
    flags, operands = options(words, GH_VALUED)
    body = {}
    for name, value in flags:
        key, _, held = value.partition("=")
        if name in ("-f", "--raw-field", "-F", "--field") and body is not None:
            body[key] = None if name in ("-F", "--field") and held[:1] == "@" else held
        if name == "--input":
            body = read_body(value, here) if here and value != "-" else None
    method = next((value.upper() for name, value in flags if name in ("-X", "--method")),
                  "POST" if body != {} else "GET")
    return method, operands[0] if operands else "", body


def runner(word):
    name = os.path.basename(word)
    return "python" if re.fullmatch(r"(?:python|pypy)[\d.]*", name) else name


@functools.cache
def gh_aliases(assigned, here):
    try:
        done = subprocess.run(["gh", "alias", "list"], capture_output=True, text=True,
                              timeout=min(15, left()), check=False, cwd=here or None,
                              env={**os.environ, **{name: os.path.expanduser(value) for name, value in
                                                    (word.split("=", 1) for word in assigned)}})
    except subprocess.TimeoutExpired:
        deny(UNREADABLE.format(what="the gh aliases before its time limit"))
    except (OSError, subprocess.SubprocessError):
        return {}
    aliases, name = {}, ""
    for line in done.stdout.splitlines():
        if line[:1] in (" ", "\t") and name:
            aliases[name] += ("\n" if aliases[name] else "") + line.strip()
            continue
        name, _, value = (part.strip() for part in line.partition(":"))
        aliases[name] = "" if value[:1] in ("|", ">") else unquoted(value)
    return aliases


def unquoted(value):
    if len(value) > 1 and value[0] == value[-1] == "'":
        return value[1:-1].replace("''", "'")
    if len(value) > 1 and value[0] == value[-1] == '"':
        return json.loads(value)
    return value


def curl_configured(called, here, prefix):
    flags, _ = options(called[1:], HTTP_VALUED)
    homes = {**os.environ, **dict(word.split("=", 1) for word in prefix
                                  if word.partition("=")[0] in CURL_HOMES)}
    if found := next((homes[name] for name in CURL_HOMES
                      if "$" in homes.get(name, "") or "`" in homes.get(name, "")), None):
        deny(UNREADABLE.format(what=f"which curl config {found} names"))
    default = [] if called[1:2] in (["-q"], ["--disable"]) else [next(
        (path for name, file in zip(CURL_HOMES, (".curlrc", "curlrc", ".curlrc")) if homes.get(name)
         for path in [os.path.join(here, os.path.expanduser(homes[name]), file)]
         if os.path.isfile(path)), None)]
    added = []
    for file in [*filter(None, default), *(value for name, value in flags
                                            if name in ("-K", "--config"))]:
        path = os.path.join(here, os.path.expanduser(file))
        if file == "-" or "$" in file or "`" in file or not os.path.isfile(path):
            deny(UNREADABLE.format(what=f"the curl config {file}"))
        try:
            text = Path(path).read_text()
        except (OSError, UnicodeError):
            deny(UNREADABLE.format(what=f"the curl config {file}"))
        for line in filter(None, map(str.strip, text.splitlines())):
            found = CURL_CONFIG_LINE.match(line)
            if line.startswith("#"):
                continue
            if not found:
                deny(UNREADABLE.format(what=f"the line {line} of the curl config {file}"))
            name, value = found.groups()
            name = name if name.startswith("-") else ("-" if len(name) == 1 else "--") + name
            if name in ("-K", "--config"):
                deny(UNREADABLE.format(what=f"the curl config {file}, which reads another"))
            added += [name, *shlex.split(value)[:1]]
    return [called[0], *added, *called[1:]]


def read_body(text, here=""):
    try:
        held = json.loads(Path(os.path.join(here, text)).read_text() if here else text)
    except (OSError, ValueError):
        return None
    return held if isinstance(held, dict) else None


# @req> REQ-30013664@ijHTWP75cTcK rbhjoy
def refuse_api_write(words, here, said, expanded=False):
    called = invoked(words)
    place = (here, [], {})
    if called[:1] == ["gh"] and len(called) > 1 and not expanded:
        prefix = words[:len(words) - len(called)]
        assigned = tuple(word for word in prefix if word.partition("=")[0] in GH_CONFIG_HOMES)
        if found := next((word for word in assigned if "$" in word or "`" in word), None):
            deny(UNREADABLE.format(what=f"which gh config {found} names"))
        expansion = gh_aliases(assigned, here).get(called[1])
        if called[1:3] == ["alias", "import"]:
            deny(UNREADABLE.format(what="the aliases gh alias import sets"))
        if called[1:3] == ["alias", "set"]:
            flags, operands = options(called[3:], ())
            if len(operands) < 2 or operands[1] == "-":
                deny(UNREADABLE.format(what="the alias gh alias set defines"))
            shell = any(name in ("-s", "--shell") for name, _ in flags)
            expansion = ("!" if shell and not operands[1].startswith("!") else "") + operands[1]
            called = ["gh", operands[0]]
        if expansion is not None and expansion.startswith("!"):
            args = called[2:]
            judge_shell(re.sub(r"\"?\$([@*]|\d+)\"?", lambda found: shlex.join(args)
                               if found.group(1) in "@*" else shlex.quote(
                args[int(found.group(1)) - 1] if 0 < int(found.group(1)) <= len(args) else ""),
                               expansion[1:]), here)
        elif expansion is not None:
            args, parts = called[2:], shlex.split(expansion, comments=True)
            spelled = [re.sub(r"\$(\d+)", lambda found: args[int(found.group(1)) - 1]
                              if 0 < int(found.group(1)) <= len(args) else "", word)
                       for word in parts]
            used = {int(n) for word in parts for n in re.findall(r"\$(\d+)", word)}
            words = [*prefix, "gh", *spelled, *(arg for at, arg in enumerate(args, 1)
                                                if at not in used)]
            refuse_api_write(words, here, shlex.join(words), True)
            return
    if called[:1] == ["curl"]:
        called = curl_configured(called, here, words[:len(words) - len(called)])
        if found := next((word for word in called if word in ("--next", "-:")
                          or word.startswith(("--expand-", "--variable"))
                          or word[:1] == "-" and word[1:2] != "-" and ":" in word), None):
            deny(UNREADABLE.format(what=f"which request curl sends past {found}"))
    if called[:2] == ["gh", "api"]:
        method, endpoint, body = gh_api_request(called[2:], here)
        slug, targets = api_targets(endpoint, method, body, said)
        guard_default(f"gh api {endpoint}", place, targets, slug)
        return
    if called[:3] == ["gh", "repo", "sync"]:
        flags, operands = options(called[3:], ("-b", "--branch", "-s", "--source"))
        if operands:
            guard_default(f"gh repo sync {operands[0]}", place, [next(
                (value for name, value in flags if name in ("-b", "--branch")), "")], operands[0])
        return
    found = next(filter(None, map(GITHUB_API.search, called)), None)
    if not found:
        return
    httpie = called[0] in HTTPIE
    flags, operands = options(called[1:], () if httpie else HTTP_VALUED)
    sent = [] if httpie else [(name, value) for name, value in flags if name in HTTP_SENDS]
    pairs = [word.partition("=") for word in operands
             if "=" in word and word.find("=") != word.find("==") and not GITHUB_API.search(word)]
    data = next((value for name, value in sent if name in HTTP_BODY), None)
    body = (read_body(data) if data is not None and data[:1] != "@"
            else None if sent else {key.rstrip(":"): None if key.endswith(":") or value[:1] == "@"
                                    else value for key, _, value in pairs})
    method = next((value.upper() for name, value in reversed(flags)
                   if name in ("-X", "--request", "--method")), None) or next(
        (word for word in operands if word in METHODS), None) or (
        "PUT" if any(name in ("-T", "--upload-file") for name, _ in sent)
        else "POST" if sent or pairs else "GET")
    slug, targets = api_targets(found.group(), method, body, said)
    guard_default(f"{called[0]} to api.github.com{found.group(1) or ''}", place, targets, slug)


# @req> REQ-75038049@zv2WExRPUXOy rvzbno
def refuse_unheld_script(words, here, fed=()):
    start = len(words) - len(invoked(words))
    # @req+ REQ-38681394@OH393HQiAa22 7ojhwq
    head = invoked(words[:start - 1]) if start else []
    if (start and runner(words[start - 1]) in RUNNERS
            and not (head and head[0] in LAUNCHERS and "run" not in head)):
        start -= 1
    # @req- 7ojhwq
    called = words[start:]
    # @req+ REQ-38681394@OH393HQiAa22 4fp4l7
    launcher = os.path.basename(called[0]) if called else ""
    if launcher == "uvx" or launcher in LAUNCHERS and "run" in called[1:]:
        rest = called[1:] if launcher == "uvx" else called[called.index("run") + 1:]
        if found := next((word for word in called if "$" in word or "`" in word), None):
            deny(UNREADABLE.format(what=f"which file {called[0]} run runs past {found}"))
        moved = [value for flag, value in itertools.pairwise(called) if flag in ("--directory", "-C")]
        moved += [word.partition("=")[2] for word in called if word.startswith("--directory=")]
        cwd = os.path.join(here, os.path.expanduser(moved[-1])) if moved else here
        for flag, value in itertools.pairwise([*rest, ""]):
            module = value if flag in ("-m", "--module") else flag.partition("=")[2] \
                if flag.startswith("--module=") else None
            if module:
                refuse_unheld_script(["python", "-m", module], cwd)
        for at, word in enumerate(rest):
            if word.startswith("-"):
                continue
            bases = [base for base in (cwd, here)
                     if os.path.isfile(os.path.join(base, os.path.expanduser(word)))]
            if bases:
                judge_run(word, os.path.join(bases[0], os.path.expanduser(word)), False, here)
            elif word.endswith(".py"):
                # @req> REQ-51296881@8h-e1bOYkZtT 7ar5bm
                deny(UNWRITTEN_SCRIPT.format(what=f"{word}, which does not exist yet"))
            if runner(word) in (*RUNNERS, *SCRIPT_RUNNERS) or not (
                    at and rest[at - 1].startswith("-") and "=" not in rest[at - 1]):
                refuse_unheld_script(rest[at:], cwd, fed)
                for script in scripts_within(rest[at:], cwd):
                    judge_shell(script, cwd)
                break
        return
    # @req- 4fp4l7
    if not called:
        return
    for at, run in enumerate(called if os.path.basename(called[0]) == "find" else ()):
        if run in ("-execdir", "-okdir"):
            inner = list(itertools.takewhile(lambda word: word not in (";", "+"), called[at + 1:]))
            refuse_unheld_script(inner, "")
            for script in scripts_within(inner, ""):
                judge_shell(script, "")
    # @req+ REQ-38681394@OH393HQiAa22 pqnkpz
    raw, key = called[0], runner(called[0])
    if key in SCRIPT_RUNNERS:
        for script, dotted in [(raw, False)] * ("/" in raw) + handed(
                called[1:], here, SCRIPT_RUNNER_VALUED.get(key, ())):
            judge_named(raw, script, dotted, here)
        return
    file, module = (raw if key not in RUNNERS and "/" in raw else None), False
    for at, (previous, word) in enumerate(itertools.pairwise(called), 1) if key in RUNNERS else ():
        inline = RUNNERS[key]
        for loaded in required(called, word if previous == "-r" else word[2:], here) if key == "ruby" and (
                previous == "-r" or re.match("-r.", word)) else ():
            judge_run(raw, loaded, False, here)
        if inline and (word == "-" or "s" in inline and short_flagged([word], "s")):
            break
        if inline and (word.startswith(("--eval", "--print"))
                       or any(short_flagged([word], letter) for letter in inline)):
            return
        module = key == "python" and re.fullmatch(r"-[^-WXc]*m", previous) is not None
        if module or (not word.startswith("-") or not inline) and previous not in RUN_VALUED.get(
                key, ()):
            file = word.replace(".", "/") if module else word
            for script, dotted in (handed(called[at + 1:], here, SCRIPT_RUNNER_VALUED.get(word, ()))
                                   if module and word in SCRIPT_RUNNERS else ()):
                judge_named(raw, script, dotted, here)
            break
    if file:
        judge_named(raw, file, module, here)
    elif RUNNERS.get(key):
        for script in fed:
            judge_run(raw, script, False, here)
    # @req- pqnkpz


def required(called, name, here):
    folders = ["", *(word[2:] or value for word, value in itertools.pairwise([*called, ""]) if word.startswith("-I"))]
    return [path for folder in folders for path in (os.path.join(folder, name), os.path.join(folder, name + ".rb"))
            if os.path.isfile(held := os.path.realpath(os.path.join(here, path))) or held in CALL_TEXT["written"]] or [
                name] * (not re.fullmatch(r"\w[\w/-]*", name))


def judge_named(raw, file, module, here):
    for folder in (*module_folders(here), "") if module else ("",):
        for part in itertools.accumulate(os.path.normpath(file).split("/") if module else (), "{}/{}".format):
            if part.strip("./") and os.path.isfile(held := os.path.join(here, folder, part, "__init__.py")):
                judge_run(raw, held, False, here)
        judge_run(raw, os.path.join(folder, file), module, here)


def handed(words, here, valued):
    scripts = []
    for named in (word.partition("::")[0] for previous, word in itertools.pairwise(["", *words])
                  if not word.startswith("-") and previous not in valued):
        spelled = os.path.join(here, os.path.expanduser(named))
        if here and "$" not in named and "`" not in named and GLOB_CHAR.search(named):
            scripts += [(path, False) for form in bounded(spelled) for path in matches(form)
                        if os.path.isfile(path)]
            continue
        file = ("$" in named or "`" in named or named.endswith(".py") or not here
                or os.path.isfile(spelled))
        scripts.append((named, False) if file else (named if "/" in named else named.replace(".", "/"), True))
    return scripts


def stdin_files(said):
    words, bare = tokens_of(said), tokens_of(masked(said))
    return tuple(word[found.end():] or following
                 for word, mask, following in zip(words, bare, [*words[1:], ""])
                 if (found := REDIRECTION.match(mask)) and found[0].lstrip("0") == "<")


def piped_files(pipeline, at, here):
    files = []
    for part in pipeline[:at]:
        called = invoked(argv(heading(part))[0])
        files += stdin_files(heading(part))
        files += [word for word in called[1:] if not word.startswith("-") and (
            called[0] == "cat" or not here
            or os.path.isfile(held := os.path.realpath(os.path.join(here, os.path.expanduser(word))))
            or held in CALL_TEXT["written"])]
    return tuple(files)


@functools.cache
def project_tree():
    root = Path(os.path.realpath(os.environ.get("CLAUDE_PROJECT_DIR") or "/"))
    return str(next((folder for folder in (root, *root.parents)
                     if (folder / ".git").exists()), root))


def inside_project(path):
    forms = (os.path.normpath(path), os.path.realpath(path))
    return any(form.startswith(("/dev/", "/proc/")) for form in forms) or Path(
        forms[1]).is_relative_to(project_tree())


def absolute_corpus(text):
    home = os.path.expanduser("~")
    trees = {project_tree(), os.path.abspath(os.environ.get("CLAUDE_PROJECT_DIR") or "/")}
    trees |= {prefix + tree[len(home):] for prefix in ("~", "$HOME", "${HOME}")
              for tree in trees if tree.startswith(home + "/")}
    return next((found[0] for tree in trees
                 for found in re.finditer(re.escape(tree.rstrip("/")) + r"/[^\s'\"`]*", text)
                 if CORPUS_DIR.search(found[0])
                 or re.search(rf"/{CORPUS_ROOT_NAME}/*(?![\w./-])", found[0])), None)


# @req> REQ-75038049@zv2WExRPUXOy yu277l
def judge_run(raw, file, module, here):
    for path in [*CALL_TEXT["written"]] if "{}" in file and file not in CALL_TEXT["written"] else ():
        judge_run(raw, path, module, here)
    spelled = os.path.expanduser(file)
    # @req> REQ-51296881@8h-e1bOYkZtT uriskw
    if EXPANSION.search(file) and "$(" not in file and "`" not in file:
        deny(UNSPELLED_RUN.format(what=f"which file {raw} runs"))
    if ("$" in file or "`" in file or spelled.startswith("~")
            or not here and not os.path.isabs(spelled)):
        deny(UNREADABLE.format(what=f"which file {raw} runs"))
    path = os.path.realpath(os.path.join(here, spelled))
    package = module or os.path.isdir(path)
    started = os.path.join(path, "__main__.py")
    if module and os.path.isfile(os.path.join(path, "__init__.py")) and os.path.isfile(started):
        judge_run(raw, started, False, here)
    path = (path + ".py" if module and (at_hand(path + ".py") or not at_hand(started) and named_in_call(path + ".py", here))
            else started if package else path)
    inside = inside_project(path)
    reaches = inside or not here or inside_project(here)
    # @req> REQ-77453691@DQIX4tx3U57I unffvf
    # @req+ REQ-86738891@9LNvHbeCG7Wj mckggb
    bodies = sorted(written_to(path))
    for written in (*bodies, "\n".join(bodies)) if bodies else ():
        found = CORPUS_DIR.search(flatten(written)) or ROOT_QUOTED.search(written)
        named = (found and (reaches or shell_reads(raw, file, path, written, (*SHELLS, "fish")))
                 and found.group() or absolute_corpus(written)
                 or names_plugin(written) and "the reqctl plugin's own folder")
        if named:
            deny(WRITTEN_SCRIPT.format(file=file, found=named))
        shell_commands(raw, file, path, written, here)
    # @req- mckggb
    if not os.path.isfile(path):
        if not reaches or package and not named_in_call(path, here):
            return
        # @req> REQ-51296881@8h-e1bOYkZtT sjnsuk
        deny(UNWRITTEN_SCRIPT.format(what=f"{file}, which does not exist yet"))
    try:
        data = Path(path).read_bytes()
    except OSError:
        if not reaches:
            return
        deny(UNREADABLE.format(what=file))
    # @req+ REQ-73257010@MofkZ7_ctoTL e3l4gq
    whole = data.decode(errors="replace")
    fingerprinted = (Path(path).is_relative_to(PLUGIN_ROOT) and not CALL["changes_environment"]
                     and hashlib.sha256(data).hexdigest() in FINGERPRINTS)
    if names_plugin(whole) and not fingerprinted and not held_unchanged(path):
        deny(PLUGIN_SCRIPT.format(file=file))
    # @req- e3l4gq
    # @req> REQ-77453691@DQIX4tx3U57I pee7g3
    shell_commands(raw, file, path, whole, here)
    text = flatten(whole) if CORPUS_ROOT_NAME.encode() in data else ""
    found = CORPUS_DIR.search(text) or ROOT_QUOTED.search(text) or ROOT_QUOTED.search(whole)
    named = absolute_corpus(text)
    if not found and not named:
        return
    if fingerprinted:
        return
    if not inside:
        if named:
            deny(ABSOLUTE_SCRIPT.format(file=file, found=named))
        if reaches:
            deny(OUTSIDE_SCRIPT.format(file=file, found=found.group()))
        return
    if not held_unchanged(path):
        deny(UNHELD_SCRIPT.format(file=file, found=found.group() if found else named))


# @req+ REQ-86738891@9LNvHbeCG7Wj wfo6wy
@functools.cache
def assigned_in(said):
    values = assignments(scan(said))
    for name, words in re.findall(r"(?<![\w-])for\s+([A-Za-z_]\w*)\s+in\s([^;\n]*)", said):
        values.setdefault(name, set()).update(words.translate(UNQUOTED).split())
    return values


@functools.cache
def places_named(target, said):
    folder, named, rest = target.partition("$")
    alts = {named + rest}
    for _ in range(target.count("$")):
        alts = {new for alt in alts for new in [*resolved(alt, assigned_in(said))] or [alt]}
        if len(alts) > 256:
            deny(UNREADABLE.format(what=f"{target}, past 256 assigned values"))
    return {os.path.realpath(alt if os.path.isabs(alt) else folder + alt) for alt in map(os.path.expandvars, alts)}
# @req- wfo6wy


def written_to(path):
    return set().union(*(bodies for target, bodies in CALL_TEXT["written"].items() if target == path or "$" in target and any(
        path in places_named(target, said) for said in CALL_TEXT["said"])))


def at_hand(path):
    return os.path.isfile(path) or written_to(path)


MAKERS = {"touch", "tee", "curl", "wget", "tar", "unzip", "patch"}
COPIERS = {"cp", "mv", "ln", "install", "rsync"}


# @req+ REQ-75038049@zv2WExRPUXOy 4hb3tj
@functools.cache
def made_by(said):
    parts = [*map(heading, itertools.chain.from_iterable(scan(AMP_REDIRECT.sub(" ", said.replace("&>", ">")))))]
    made = []
    for part in parts[:max((at for at, part in enumerate(parts) if " -m " in part), default=len(parts))]:
        words = [word.strip("()") for word in argv(part)[0] if not word.startswith("-")]
        tools = {*map(os.path.basename, words)}
        made += [part[found.start(1):found.end(1)].translate(UNQUOTED) for found in REDIRECT_TARGET.finditer(masked(part))]
        made += words[-1:] if tools & COPIERS else words if tools & MAKERS else []
    return made
# @req- 4hb3tj


def named_in_call(path, here):
    return bool(written_to(path)) or any(
        os.path.basename(path) == os.path.basename(word) and path == os.path.realpath(
            os.path.join(here, os.path.expanduser(word)))
        for said in CALL_TEXT["said"] if os.path.basename(path) in said for word in made_by(said))


# @req> REQ-75038049@zv2WExRPUXOy smec3p
def module_folders(here):
    values = [os.environ.get("PYTHONPATH", ""), *(
        value for said in CALL_TEXT["said"] for found in re.finditer(
            r"(?<![\w$])PYTHONPATH\+?=((?:\"[^\"]*\"|'[^']*'|[^\s;&|'\"])*)", said)
        for value in (found[1], *resolved(found[1], assigned_in(said))))]
    return sorted({folder for value in values for folder in os.path.expandvars(WORKING_FOLDER.sub(
        lambda _: here, value.translate(UNQUOTED))).split(":") if folder and "$" not in folder})


def held_unchanged(path):
    if not inside_project(path):
        return False
    place = (os.path.dirname(path), [], {})
    held = git_reads(["rev-parse", "--verify", "-q",
                      "refs/remotes/origin/HEAD:./" + os.path.basename(path)], place)
    return bool(held) and held == git_reads(["hash-object", "--no-filters", "--", path], place)


# @req> REQ-77453691@DQIX4tx3U57I a3hs6r
def shell_reads(raw, file, path, text, shells=SHELLS):
    first = text.partition("\n")[0]
    ran = next((name for name in map(runner, first[2:].split() if first.startswith("#!") else ())
                if name != "env" and not name.startswith("-") and "=" not in name),
               "python" if path.endswith(".py") and raw != file else "sh")
    return (runner(raw) in (*shells, "source", ".")
            or os.path.basename(raw) == os.path.basename(file) and (first.startswith("#!") or "\0" not in first[:80])
            and (ran in shells or ran not in RUNNERS))


def shell_commands(raw, file, path, text, here):
    if shell_reads(raw, file, path, text) and (path, here, text) not in CALL_TEXT["running"]:
        CALL_TEXT["running"].add((path, here, text))
        judge_shell(text, here)


def written_texts(part):
    said = heading(part)
    hidden = masked(said)
    called = invoked(argv(said)[0])
    opened = next((found for start in HEREDOC.finditer(hidden)
                   if (found := heredoc_at(said, start.start()))), None)
    if opened:
        delimiter, _, dash, _ = opened
        body = "\n".join(itertools.takewhile(
            lambda line: (line.lstrip("\t") if dash else line) != delimiter,
            part[len(said) + 1:].split("\n")))
    elif not (body := printed(called)):
        return []
    targets = [said[found.start(1):found.end(1)] for found in REDIRECT_TARGET.finditer(hidden)
               if "&" not in found.group() and (opened or not hidden[:found.start()][-1:].strip("1 \t"))]
    if called[:1] == ["tee"]:
        targets += [word for word in called[1:] if not word.startswith("-")]
    return [(target.strip("'\""), body) for target in targets]


# @req> REQ-86738891@9LNvHbeCG7Wj jlbas6
def printed(called):
    tool, *rest = called or [""]
    rest = rest[1:] if tool == "printf" and rest[:1] == ["--"] else rest
    if (tool not in ("printf", "echo") or not rest or rest[0].startswith("-")
            or any(char in word for word in rest for char in "$`")
            or tool == "printf" and (len(rest) > 1 or "%" in rest[0]
                                     or "\\" in rest[0].replace("\\n", ""))
            or tool == "echo" and any("\\" in word for word in rest)):
        return None
    return rest[0].replace("\\n", "\n") if tool == "printf" else " ".join(rest) + "\n"


def function_bodies(text):
    hidden = masked(text)
    closing = {"{": "}", "(": ")"}
    for found in FUNCTION_BODY.finditer(hidden):
        opener, depth = found.end() - 1, 0
        for at in range(opener, len(hidden)):
            depth += (hidden[at] == hidden[opener]) - (hidden[at] == closing[hidden[opener]])
            if not depth:
                break
        else:
            deny(UNREADABLE.format(what=f"where the shell function {found[1] or found[2]} ends"))
        CALL_TEXT["bodies"].setdefault(found[1] or found[2], set()).add(text[opener + 1:at])


def substituted(body, args):
    def put(found):
        key = found[found.lastindex]
        if key == "#":
            return str(len(args))
        named = args if key in "@*" else args[int(key) - 1:int(key)]
        if not found[0].startswith('"'):
            return shlex.join(re.findall("[^ \t\n]+", " ".join(named)))
        return shlex.join(named) if key == "@" else shlex.quote(" ".join(named))
    return POSITIONAL.sub(put, body)


BARE_ROOTS = (".", "..", "/", "~")
BARE_SWEEP = (*BARE_ROOTS, "*")


def dotted(found):
    dots = [dot for dot in (".", "..") if expands_to(found[0], dot)]
    return "{" + ",".join([found[0], *dots]) + "}" if dots else found[0]


def sweeping(targets, here, bare):
    project = os.environ.get("CLAUDE_PROJECT_DIR", "")
    above = {str(path) for root in {Path(project), Path(project).resolve()} if project
             for path in (root, *root.parents)}
    for w in filter(None, targets):
        alts = list(itertools.islice((form for alt in braced(w) for form in braced(re.sub(
            r"(?<![^/])\.[^/]*[*?[][^/]*", dotted, os.path.expanduser(alt)))), 257))
        if (os.path.normpath(w) in bare
                or "$" in w or "`" in w or w.startswith(("~+", "~-"))
                or len(alts) > 256 or SEQUENCE.search(w)
                or any("{" in alt and "," in alt for alt in alts)
                or any(expands_to(form, path) for alt in alts
                       for form in {f(os.path.join(here, alt))
                                    for f in (os.path.normpath, os.path.realpath)}
                       for path in above)
                or not here and any(not os.path.isabs(alt) and fnmatch.fnmatchcase(
                    path, "*" + os.path.normpath("/" + alt).rstrip("/").replace("[^", "[!"))
                    for alt in alts for path in above)
                or GLOB_CHAR.search(w) and any(reaches_corpus(alt, here, True) for alt in alts)):
            return w


def judge_command(said, here, stdin=(), fed=(), passed=""):
    words, unquoted = argv(said)
    # @req+ REQ-28910142@_orXQgdTjhXN ls7bvt
    at = next((at for at, word in enumerate(words) if not ASSIGNMENT.match(word)), len(words))
    name = words[at] if at < len(words) else None
    if name in CALL_TEXT["bodies"] and CALL_TEXT["calling"].count(name) < 2:
        if len(words) != len(unquoted) or any(map(UNSUBSTITUTED.search, CALL_TEXT["bodies"][name])):
            deny(UNREADABLE.format(what=f"which arguments the shell function {name} runs with"))
        # @req> REQ-58119768@WIJa7Sd_8CKi 3wlfh6
        if built := next((word for word, bare in zip(words[at + 1:], unquoted[at + 1:])
                          if EXPANSION.search(word) and not bare.startswith("'")), None):
            deny(RUNTIME_ARGUMENT.format(name=name, word=built))
        CALL_TEXT["calling"].append(name)
        for body in CALL_TEXT["bodies"][name]:
            judge_shell(substituted(body, words[at + 1:]), here, stdin, fed=fed)
        CALL_TEXT["calling"].pop()
    # @req- ls7bvt
    # @req+ REQ-75038049@zv2WExRPUXOy wumvci
    prefix = words[:len(words) - len(invoked(words))]
    if any(CHDIR.fullmatch(word) and {"env", "sudo"} & {*map(os.path.basename, prefix[:at])}
           for at, word in enumerate(prefix)):
        here = ""
    # @req- wumvci
    # @req> REQ-38681394@OH393HQiAa22 bqj2im
    fed = (*fed, *stdin_files(said))
    # @req> REQ-38681394@OH393HQiAa22 coi6sj
    if split := env_split(words):
        judge_shell(split, here, stdin, fed=fed)
    refuse_destructive_push(said)
    # @req+ REQ-70178381@2GE_TPwGTZKU dbuwzq
    subcommand, _ = git_subcommand(words)
    # @req> REQ-51296881@8h-e1bOYkZtT 4tzkdu
    if subcommand in ("apply", "am"):
        deny(f"git {subcommand} blocked: the paths it writes live inside the "
             "patch, where this guard cannot see them. Use the editing tools, "
             "and reqctl for the corpus.")
    called = invoked(words)
    operands = called[1:]
    plain = called[0] if called else None
    posed = plain is not None and EXPANSION.search(plain) is not None
    # @req> REQ-74982341@IIwAqzZV1bP3 e7ck3d
    # @req> REQ-76235768@1l5tlNlByWT6 vrjbnq
    # @req> REQ-30013664@ijHTWP75cTcK jxtur5
    # @req> REQ-36282702@AWulwIzGtu9G 7quncd
    # @req> REQ-75564975@kR-BIGM3krAM b64jr6
    # @req> REQ-60587913@64oissmU4Xo2 ckab7k
    # @req> REQ-70178381@2GE_TPwGTZKU ao42pp
    if posed and any(f"git-{sub}" in text for text in (plain, EXPANSION.sub("", plain))
                     for sub in (*JUDGED_GIT, *MOVERS)):
        deny(UNREADABLE.format(what=f"which git command {plain} runs"))
    # @req> REQ-74982341@IIwAqzZV1bP3 4a5bsj
    # @req> REQ-76235768@1l5tlNlByWT6 vt4nrs
    # @req> REQ-30013664@ijHTWP75cTcK iwz7i7
    # @req> REQ-36282702@AWulwIzGtu9G qwtlue
    # @req> REQ-75564975@kR-BIGM3krAM soebre
    # @req> REQ-60587913@64oissmU4Xo2 6qzcqn
    # @req> REQ-70178381@2GE_TPwGTZKU ivxbcb
    # @req> REQ-59919160@eEBU6tuB77Dq aypjvn
    if (plain == "git" or DASHED_GIT.fullmatch(plain or "") or sed_calls(words, called)) and any(
            map(expands, unquoted[len(words) - len(called) + 1:])):
        if sequenced := next((word for word in unquoted[len(words) - len(called) + 1:]
                              if BASH_SEQUENCE.search(word)), None):
            deny(UNREADABLE.format(what=f"which words {sequenced} expands to"))
        judge_shell(brace_expanded(words), here, stdin, passed=brace_expanded(argv(passed)[0]))
    # @req> REQ-60587913@64oissmU4Xo2 4qdiqf
    if "xargs" in map(os.path.basename, words[:len(words) - len(called)]) and (
            plain in SHELLS or plain == "git" and subcommand in (None, *JUDGED_GIT)):
        deny(UNREADABLE.format(what=f"the arguments xargs hands {plain} from standard input"))
    # @req> REQ-51296881@8h-e1bOYkZtT jcpru4
    if plain == "patch":
        deny("patch(1) blocked: the paths it writes live inside the diff, "
             "where this guard cannot see them. Use the editing tools, and "
             "reqctl for the corpus.")
    # @req- dbuwzq
    # @req> REQ-74982341@IIwAqzZV1bP3 cqinxo
    # @req> REQ-36282702@AWulwIzGtu9G pojxpe
    if hidden := next((word for word in unquoted[:len(words) - len(called) + 1]
                       if not word.partition("=")[0].isidentifier() and expands(word)), None) or (
            (setter := any(map(SETTER.search, words)) or "printf" in words
             and any(alt.startswith("-v") for word in words for alt in bounded(word)))
            or plain != "git") and next((
            word for word in (words if setter else words[:len(words) - len(called)])
            if (setter or "=" in word) and any(name in alt for alt in bounded(word)
                                               for name in (*READ_ENV, "GIT_CONFIG"))), None) or (
            setter and next((word for word in unquoted if any(map(expands, bounded(word)))), None)):
        deny(UNREADABLE.format(what=f"which command or repository {hidden} leads to"))
    # @req> REQ-21901290@fc_rdI5ms5IC 2vz6iw
    # @req> REQ-22704490@u7IClIQOfStA 6cxbfo
    if removes_recursively(called):
        # @req> REQ-51296881@8h-e1bOYkZtT mo2oby
        if "xargs" in map(os.path.basename, words[:-len(called)]):
            deny(f"{posing_as(plain, 'rm')} -r fed by xargs blocked: the paths it deletes arrive on "
                 "standard input, where the guard cannot see them. Name the paths to delete"
                 f"{'' if plain == 'rm' else ', and the command outright'}.")
        # @req> REQ-51296881@8h-e1bOYkZtT 7sfcit
        if swept := sweeping(operands, here, BARE_SWEEP):
            deny(f"{posing_as(plain, 'rm')} -r of '{swept}' blocked: it sweeps the requirements "
                 "corpus along with everything else. Name the paths to delete"
                 f"{'' if plain == 'rm' else ', and the command outright'}.")
    # @req> REQ-91051324@ljHcdWSG-nys vdn4ok
    # @req> REQ-22704490@u7IClIQOfStA mrkvmj
    # @req> REQ-21901290@fc_rdI5ms5IC jpcmtc
    if (plain == "find" or posed) and (
            (deleting := any("-delete" in bounded(w) for w in operands))
            or any(removes_recursively(invoked(list(itertools.takewhile(
                lambda word: word not in (";", "+"), operands[at + 1:]))))
                for at, word in enumerate(operands) if word in FIND_RUNS)):
        at = 0
        while at < len(operands) and (operands[at] in ("-H", "-L", "-P", "-D", "--")
                                      or operands[at].startswith("-O")):
            at += 2 if operands[at] == "-D" else 1
        points = list(itertools.takewhile(
            lambda word: not word.startswith("-") and word not in ("(", "!"),
            operands[at:])) or ["."]
        # @req> REQ-51296881@8h-e1bOYkZtT 4k6mvu
        if swept := sweeping(points, here, BARE_ROOTS):
            deny(f"{posing_as(plain, 'find')} {'-delete' if deleting else 'running rm -r'} from "
                 f"'{swept}' blocked: it could reach the "
                 "project root, a folder above it, or the requirements corpus. Start find "
                 "from the folder that holds what it should delete"
                 f"{'' if plain == 'find' else ', and name the command outright'}.")
    for word in words:
        if "git" in word and "push" in word and word not in ("git", "push"):
            refuse_destructive_push(word)
    # @req+ REQ-75564975@kR-BIGM3krAM vreqvm
    if writes_origin_head(said, plain, here):
        deny(MOVES_ORIGIN_HEAD.format(what=said.strip()))
    refuse_moving_origin_head(words, here)
    # @req- vreqvm
    # @req> REQ-30003727@hxeWJAbWlac7 euswxj
    if writes_origin_head(said, plain, here, ORIGIN_REF_FILE) or writes_origin_refs(words, here):
        deny(MOVES_ORIGIN_REF.format(what=said.strip()))
    # @req> REQ-87108792@K7z-CFNGy8V_ 54vj5d
    if writes_pass_record(said, words, here, stdin):
        deny(PASS_WRITE.format(target=said.strip()))
    # @req> REQ-62315271@1tyDGuqT4pyh 7p5inp
    if opens_pull_request(called, here):
        refuse_unpassed_opening(said.strip(), here)
    # @req> REQ-60907337@VippyfXWAiv2 4oqzpv
    refuse_unresolved_remote(words, here)
    refuse_commit_on_default(words, here)
    refuse_moving_default(words, here)
    refuse_push_to_default(words, here)
    # @req> REQ-60587913@64oissmU4Xo2 j3bx6n
    refuse_configured_force(words, here)
    refuse_api_write(words, here, said)
    # @req> REQ-38681394@OH393HQiAa22 ty4woi
    refuse_unheld_script(words, here, fed)
    refuse_discarding_work(words, here)
    # @req+ REQ-59919160@eEBU6tuB77Dq 3oiu7h
    sent = argv(passed)[0]
    # @req> REQ-38681394@OH393HQiAa22 aimxum
    for script, told in paired(scripts_within(words, here), scripts_within(sent, here) if plain in (
            *SHELLS, "eval") and invoked(sent)[:1] == [plain] else []):
        judge_shell(script, here, stdin, fed=fed, passed=told)
    # @req- 3oiu7h
    # @req> REQ-59919160@eEBU6tuB77Dq fwdndw
    for at in sed_calls(words, called):
        for script in sed_runs(words, sent, at, here):
            judge_shell(script, here, stdin)
    if reads_script(called):
        for script in stdin:
            judge_shell(script, here)


def env_split(words):
    for at, word in enumerate(words[:len(words) - len(invoked(words))]):
        found = re.fullmatch(r"-[i0v]*S(.*)|--split-string(?:=(.*))?", word)
        if found and "env" in map(os.path.basename, words[:at]):
            value, rest = found[1] or found[2], words[at + 1:]
            if not value:
                value, rest = (rest or [""])[0], rest[1:]
            if "\\" in value:
                deny(UNREADABLE.format(what=f"which command env {word} runs"))
            return " ".join([*map(shlex.quote, words[:at]), value, *map(shlex.quote, rest)])
    return None


def removes_recursively(called):
    return (called[:1] == ["rm"] or any(map(EXPANSION.search, called[:1]))) and any(
        (len(w) > 2 and "--recursive".startswith(w))
        or (w.startswith("-") and not w.startswith("--") and "r" in w.lower())
        for w in called[1:])


def posing_as(plain, tool):
    return tool if plain == tool else f"{plain}, which the guard cannot tell from {tool},"


def scripts_within(words, here):
    tool, *rest = invoked(words) or [""]
    if tool in SHELLS:
        at = next((i for i, word in enumerate(rest) if short_flagged([word], "c")), None)
        return [] if at is None else [word for word in rest[at + 1:] if not word.startswith("-")]
    if tool == "eval":
        return [" ".join(rest)]
    # @req> REQ-87756511@pfGFNVXvvkY8 mruohq
    if tool == "trap":
        rest = rest[rest[:1] == ["--"]:]
        return rest[:1] if len(rest) > 1 and not rest[0].startswith("-") else []
    if tool == "find":
        return [" ".join(word if UNQUOTED_WORD.fullmatch(word) else shlex.quote(word)
                         for word in itertools.takewhile(lambda word: word not in (";", "+"),
                                                         rest[at + 1:]))
                for at, word in enumerate(rest) if word in FIND_RUNS]
    # @req> REQ-74982341@IIwAqzZV1bP3 b75cgx
    # @req> REQ-76235768@1l5tlNlByWT6 rnakdc
    # @req> REQ-30013664@ijHTWP75cTcK lgiylq
    # @req> REQ-36282702@AWulwIzGtu9G j72czn
    # @req> REQ-75564975@kR-BIGM3krAM qnq6pl
    # @req> REQ-60587913@64oissmU4Xo2 lj6sn6
    # @req> REQ-70178381@2GE_TPwGTZKU yxuqs4
    if DASHED_GIT.fullmatch(tool) and any(tool[4:] in git_commands(kinds)
                                          for kinds in ("builtins", "main,others")):
        return [shlex.join([*words[:len(words) - len(rest) - 1], "git", tool[4:], *rest])]
    split = git_split(words)
    # @req> REQ-76235768@1l5tlNlByWT6 2j3niw
    if split and split[2] == "filter-branch":
        # @req+ REQ-83496373@HRzSsUNslyHh clsc3e
        scripted = next((name for name in (word.partition("=")[0] for word in split[3])
                         if name in FILTER_SCRIPTS), None)
        if scripted:
            deny(FILTER_SCRIPTED.format(flag=scripted))
        # @req- clsc3e
        return []
    if not split or any(split[2] in git_commands(kinds) for kinds in ("builtins", "main,others")):
        return []
    prefix, options, subcommand, args = split
    place = located(words, here)
    value = git_sees(["config", "--default", "", "--get", f"alias.{subcommand}"], place)
    if not value.strip():
        deny(UNKNOWN_GIT.format(subcommand=subcommand))
    if value.startswith("!"):
        top = git_sees(["rev-parse", "--show-toplevel"], place)
        return [f"cd {shlex.quote(top.strip())} && "
                + " ".join([value[1:].strip(), *map(shlex.quote, args)])]
    return [shlex.join([*prefix, "git", *options, *tokens_of(value), *args])]


def braced(word, room=256):
    found = room and min(filter(None, (BRACE.search(word), BASH_SEQUENCE.search(word))),
                         key=re.Match.start, default=None)
    if not found:
        yield word
        return
    choices = (found.group(1).split(",") if found.re is BRACE
               else list(itertools.islice(sequence(found.group()[1:-1]), room + 1)))
    for choice in choices:
        yield from braced(word[:found.start()] + choice + word[found.end():], room // len(choices))


def sequence(spec):
    first, last, *step = spec.split("..")
    stride = abs(int(step[0])) if step and int(step[0]) else 1
    if first.isalpha():
        start, end = ord(first), ord(last)
        return map(chr, range(start, end + (end >= start or -1), stride if end >= start else -stride))
    start, end = int(first), int(last)
    width = max(len(first), len(last)) if any(re.match(r"[+-]?0\d", n) for n in (first, last)) else 1
    return (f"{n:0{width}d}" for n in range(start, end + (end >= start or -1),
                                            stride if end >= start else -stride))


def expands_to(pattern, path):
    wanted, held = pattern.split("/"), path.split("/")
    return pattern == path or len(wanted) == len(held) and all(
        globbed(name, glob) for glob, name in zip(wanted, held))


def globbed(name, glob):
    glob, kinds = glob.replace("[^", "[!"), []
    if not POSIX_CLASS.search(glob):
        return fnmatch.fnmatchcase(name, glob)
    mark = next(chr(code) for code in itertools.count(0xE000) if chr(code) not in glob)
    glob = BRACKET.sub(lambda bracket: "[" + POSIX_CLASS.sub(
        lambda found: kinds.append(found) or mark, bracket[0][1:-1]) + "]", glob)
    pattern = fnmatch.translate(glob)
    if pattern.count(mark) != len(kinds):
        deny(UNREADABLE.format(what=f"which characters {glob} matches"))
    for found in kinds:
        if found[1] != ":" and len(found[2]) != 1:
            deny(UNREADABLE.format(what=f"which characters {found[0]} stands for"))
        held = "".join(char for char in dict.fromkeys(name) if (
            found[2] in CLASSES and CLASSES[found[2]](char) if found[1] == ":"
            else unicodedata.normalize("NFD", char)[0] == unicodedata.normalize("NFD", found[2])[0]))
        pattern = pattern.replace(mark, re.escape(held) or "/", 1)
    return re.fullmatch(pattern, name, re.DOTALL) is not None


def glob_alternatives(segment):
    if segment.startswith("{") and segment.endswith("}"):
        return segment[1:-1].split(",")
    return [segment]


# @req> REQ-22704490@u7IClIQOfStA 3r7rae
# @req> REQ-54260750@MTrWbA9_HZWY pokpqc
def is_corpus_root(word):
    for value in {spelled for whole in {word, word.rpartition("=")[2]} for spelled in bounded(whole)}:
        trimmed = os.path.normpath(EXPANSION.sub("", value)).rstrip("/")
        if trimmed and (trimmed.rsplit("/", 1)[-1] == CORPUS_ROOT_NAME or any(
                GLOB_CHAR.search(segment) and LITERAL_CHAR.search(segment)
                and any(globbed(CORPUS_ROOT_NAME, alt)
                        for alt in glob_alternatives(segment))
                for segment in trimmed.split("/"))):
            return True
    return False


def segments_hit(globs, names):
    @functools.cache
    def hit(i, j):
        if i == len(globs):
            return j == len(names)
        if globs[i] == "**":
            return hit(i + 1, j) or j < len(names) and hit(i, j + 1)
        return j < len(names) and fnmatch.fnmatchcase(names[j], globs[i]) and hit(i + 1, j + 1)
    return hit(0, 0)


def glob_hits(glob, path, unread):
    anchored = "/" in glob.rstrip("/")
    try:
        return any(segments_hit(
            ([] if anchored else ["**"]) + alt.replace("[^", "[!").strip("/").split("/"),
            path.split("/")) for alt in bounded(glob))
    except re.error:
        return unread


def last_glob(path, globs):
    verdict = None
    for glob in globs:
        negated = glob.startswith("!")
        if glob_hits(glob[negated:], path, not negated):
            verdict = not negated
    return verdict


def admits(rel, globs, kind):
    folders = list(itertools.accumulate(rel.split("/")[:-1], lambda above, name: f"{above}/{name}"))
    if any(last_glob(folder, globs) is False for folder in folders):
        return False
    verdict = last_glob(rel, globs)
    if verdict is not None:
        return verdict
    return all(glob.startswith("!") for glob in globs) and (not kind or kind in YAML_TYPES)


def searched_corpus(args, cwd):
    kind, glob = args.get("type"), args.get("glob") or ""
    if not isinstance(kind, (str, type(None))) or not isinstance(glob, str):
        deny(UNREADABLE.format(what="the type or glob field"))
    base = os.path.realpath(os.path.join(cwd, os.path.expanduser(args.get("path") or cwd)))
    if not os.path.isdir(base):
        return None
    project = os.environ.get("CLAUDE_PROJECT_DIR") or cwd
    globs = [piece for word in glob.split()
             for piece in ([word] if "{" in word else word.split(",")) if piece]
    for top in dict.fromkeys((base, *(str(above) for place in (cwd, project)
                                      for above in (Path(place), *Path(place).parents)))):
        root = os.path.realpath(os.path.join(top, CORPUS_ROOT_NAME))
        if os.path.commonpath([root, base]) not in (root, base):
            continue
        for entry in CORPUS_ENTRIES:
            held = os.path.join(root, entry)
            files = [held] if os.path.isfile(held) else [
                os.path.join(folder, name) for folder, _, names in os.walk(held) for name in names]
            if any(admits(os.path.relpath(file, base), globs, kind) for file in files
                   if os.path.commonpath([file, base]) == base):
                return root
    return None


def matches(pattern):
    left()
    found = ["/"]
    for segment in pattern.split("/")[1:]:
        if segment == "**":
            found = list(dict.fromkeys(folder for base in found for folder in below(base)))
            continue
        if not GLOB_CHAR.search(segment):
            found = [os.path.join(base, segment) for base in found]
            continue
        found = [os.path.join(base, name) for base in found for name in listing(base)
                 if expands_to(segment, name)
                 and (segment.startswith(".") or not name.startswith("."))]
    return [path for path in found if os.path.lexists(path)]


@functools.cache
def listing(base):
    if listing.cache_info().currsize >= GLOB_LIMIT:
        deny(UNREADABLE.format(what=f"a glob that lists more than {GLOB_LIMIT} folders"))
    try:
        return os.listdir(base)
    except OSError:
        return []


def reached(path, root):
    parts = path.split("/")
    for at, segment in enumerate(parts):
        rest = parts[at + 1:]
        if bool(rest) == root or not expands_to(segment, CORPUS_ROOT_NAME):
            continue
        if rest and not any(expands_to(rest[0], entry) for entry in CORPUS_ENTRIES):
            continue
        tail = "/".join(rest)
        if any(os.path.isdir(found) and (not GLOB_CHAR.search(tail) or matches(f"{found}/{tail}"))
               for found in matches("/".join([*parts[:at], CORPUS_ROOT_NAME]))):
            return True
    return False


@functools.lru_cache(maxsize=4096)
def reaches_corpus(word, cwd, root=False):
    alts = [alt for value in {word, word.rpartition("=")[2]}
            if value for alt in bounded(os.path.expanduser(EXPANSION.sub("*", value)))]
    paths = (form for alt in alts for joined in [os.path.join(cwd, alt)]
             for form in {os.path.normpath(joined), os.path.realpath(joined),
                          *(matches(joined) if "**" in alt else ())})
    return any(os.path.isabs(path) and reached(path, root) for path in paths) or not cwd and any(
        reached_unplaced(alt) for alt in alts if not os.path.isabs(alt))


def reached_unplaced(alt):
    for folder in ("", *CORPUS_FOLDERS):
        base = os.path.join(CORPUS_ROOT_NAME, folder)
        path = os.path.normpath(os.path.join(base, alt))
        within = folder and path.startswith(base + "/")
        if path == CORPUS_ROOT_NAME or (CORPUS_FILE if within else CORPUS_DIR).search(path):
            return True
    return False


def below(base):
    folders = [base]
    for folder in folders:
        left()
        folders += [path for name in sorted(listing(folder)) if not name.startswith(".")
                    and os.path.isdir(path := os.path.join(folder, name)) and not os.path.islink(path)]
    return folders


@functools.lru_cache(maxsize=4096)
def reaches_plugin(word, cwd):
    paths = (os.path.normpath(os.path.join(cwd, alt))
             for value in {word, word.rpartition("=")[2]} if value
             for alt in bounded(os.path.expanduser(EXPANSION.sub("*", os.path.expandvars(value)))))
    return any(Path(os.path.realpath(found)).is_relative_to(PLUGIN_ROOT)
               for path in paths
               for found in (path, *fnmatch.filter([str(PLUGIN_ROOT)], path),
                             *(matches(path) if GLOB_CHAR.search(path) else ())))


def sed_addresses(text):
    kept = list(text)
    for found in ANSI_C.finditer(masked(text)):
        if found[2] and SED_PLAIN.fullmatch(text, found.start(2), found.end(2)):
            kept[found.start(2):found.end(2)] = found[2]
    return "".join(kept)


def judged_words(said, here):
    words = tokens_of(said)
    called = invoked(words)
    found = sed_calls(words, called)
    written = [target for word in words[found[0] + 1:] for target in SED_WRITE.findall(word)] if found else []
    masked = words[:1] == ["sed"] and "{}" not in words and tokens_of(sed_addresses(said))
    if not masked or len(masked) != len(words):
        return words + written
    literal = (os.path.realpath(os.path.join(here or "/", word)) for word in words)
    return [word if set(hidden) != {"_"} else path if Path(path).is_relative_to(PLUGIN_ROOT) else hidden
            for word, hidden, path in zip(words, masked, literal)] + written


def sed_calls(words, called):
    return [at for at, word in enumerate(words[:len(words) - len(called) + 1]) if os.path.basename(word) == "sed"]


def sed_runs(words, passed, at, here):
    passed = passed if list(map(flatten, passed)) == list(map(flatten, words)) else words
    what = shlex.join(passed)
    parses, sent = ([sed_sources(given[at + 1:], posix) for posix in (False, True)]
                    for given in (words, passed))
    if None in parses + sent:
        deny(SED_UNJUDGED.format(what=what, why="its options do not parse"))
    files = {name for _, named in parses for name in named}
    found = [shlex.join(["sed", "-n", "-e", sed_script_file(name, here, what)]) for name in files]
    for script in {script for scripts, _ in sent for script in scripts}:
        commands = sed_commands(script)
        if commands is None:
            deny(SED_UNJUDGED.format(what=what, why="its script does not parse"))
        if "" in commands:
            deny(SED_UNJUDGED.format(what=what, why="an e command with no text or with a backslash in "
                                                    "it, or the e flag of s, runs a command the "
                                                    "script does not spell out"))
        found += commands
    return found


def sed_sources(words, posix):
    scripts, files, operands, rest = [], [], [], iter(words)
    for word in rest:
        if word == "--":
            operands += rest
            break
        if word == "-" or not word.startswith("-"):
            operands.append(word)
            if posix:
                operands += rest
                break
            continue
        kind, value = "", ""
        if word.startswith("--"):
            name, eq, value = word[2:].partition("=")
            matches = [full for full in SED_LONG if full.startswith(name)]
            full = name if name in SED_LONG else matches[0] if len(matches) == 1 else None
            if full is None:
                return None
            kind = SED_LONG[full]
            if kind in ("e", "f", "l") and not eq:
                value = next(rest, None)
        else:
            for at, letter in enumerate(word[1:], 1):
                if letter not in SED_SHORT:
                    return None
                kind = SED_SHORT[letter]
                if kind:
                    value = word[at + 1:] or (next(rest, None) if kind != "i" else "")
                    break
        if value is None:
            return None
        scripts += [value] if kind == "e" else []
        files += [value] if kind == "f" else []
    return scripts or ([] if files else operands[:1]), files


def sed_script_file(name, here, what):
    path = os.path.join(here or "", os.path.expanduser(name))
    try:
        if name != "-" and os.path.isabs(path) and os.path.isfile(path):
            return Path(path).read_text()
    except (OSError, UnicodeDecodeError):
        pass
    deny(SED_UNJUDGED.format(what=what, why=f"its script file {name} cannot be read"))


def sed_commands(script):
    found, at = [], 0
    while (at := SED_SKIP.match(script, at).end()) < len(script):
        at = sed_address(script, at)
        if at is None:
            return None
        at = SED_BLANK.match(script, at).end()
        if script.startswith(",", at):
            after = SED_BLANK.match(script, at + 1).end()
            at = sed_address(script, after)
            if at is None or at == after:
                return None
        at = SED_NOT.match(script, at).end()
        if at >= len(script):
            return None
        command, at = script[at], at + 1
        if command == "e":
            end = sed_line_end(script, at)
            found.append("" if "\\" in script[at:end] else script[at:end].strip())
            at = end
        elif command in "sy":
            at = sed_delimited(script, at, (command == "s", False))
            if at is None:
                return None
            flags = SED_FLAGS.match(script, at) if command == "s" else None
            if flags:
                found += [""] if "e" in flags[0] else []
                at = sed_line_end(script, at) if script.startswith("w", flags.end()) else flags.end()
        elif command in "aic":
            while (end := sed_line_end(script, at)) < len(script) and (end - len(script[:end].rstrip("\\"))) % 2:
                at = end + 1
            at = end
        elif command in "rRwW#":
            at = sed_line_end(script, at)
        elif command in ":btTv":
            at = SED_WORD.match(script, at).end()
        elif command in "qQlL":
            at = SED_COUNT.match(script, at).end()
        elif command not in "{}=dDgGhHnNpPxzF":
            return None
    return found


def sed_address(script, at):
    if found := SED_NUMBER.match(script, at):
        return found.end()
    if script.startswith(("/", "\\"), at):
        end = sed_delimited(script, at + script.startswith("\\", at), (True,))
        return end and SED_REGEX_FLAGS.match(script, end).end()
    return at


def sed_delimited(script, at, regexes):
    if at >= len(script) or script[at] in "\\\n":
        return None
    mark, at = script[at], at + 1
    for regex in regexes:
        while at < len(script) and script[at] != mark:
            if script[at] == "\n":
                return None
            if regex and script[at] == "[":
                at = sed_bracket(script, at + 1)
                if at is None:
                    return None
                continue
            at += 2 if script[at] == "\\" else 1
        if at >= len(script):
            return None
        at += 1
    return at


def sed_bracket(script, at):
    at += script.startswith("^", at)
    at += script.startswith("]", at)
    while at < len(script) and script[at] != "]":
        if script[at] == "\n":
            return None
        if script.startswith(("[:", "[.", "[="), at):
            end = script.find(script[at + 1] + "]", at + 2)
            at = at + 1 if end < 0 else end + 2
            continue
        at += 1
    return at + 1 if at < len(script) else None


def sed_line_end(script, at):
    return (script + "\n").find("\n", at)


def plainly_plugin(text, here):
    return names_plugin(text) or bool(here) and any(
        reaches_plugin(word, here) for word in tokens_of(text) if not EXPANSION.search(word))


def names_plugin(text):
    spelled = os.path.expandvars(ESCAPE.sub("", text).replace("~", os.path.expanduser("~")))
    return any(root in spelled for root in PLUGIN_SPELLINGS)


# @req> REQ-59919160@eEBU6tuB77Dq gffcbj
def writes_plugin(said, here, whole):
    git = GIT_READ.search(said)
    if ((READ.search(said) or git and git.group("read"))
            and not OUTPUT_FLAG.search(said) and not READ_WRITES.search(said)):
        return False
    words = judged_words(said, here)
    called = invoked(words)
    tool = runner(called[0]) if called else ""
    operands = [word for word in called[1:] if not word.startswith("-")]
    script, inline, from_stdin = program(called, here)
    if tool in RUNNERS and (inline or from_stdin) and (names_plugin(whole) or tool in PROGRAMS and any(
            reaches_plugin(word, here) for word in PROGRAM_WORD.findall(whole if from_stdin else said))):
        return True
    naming = [word for word in words if reaches_plugin(word, here)]
    if not naming and not names_plugin(said):
        return tool in WRITERS and (
            any(EXPANSION.search(os.path.expandvars(word)) for word in called[1:])
            or not here and any(not os.path.isabs(os.path.expanduser(word)) for word in operands))
    if tool in ("cd", "pushd"):
        return False
    if tool in RUNNERS:
        return inline or set(naming) - {script} or names_plugin(said.replace(script, "", 1))
    if tool in ("cp", "rsync"):
        return (not operands or reaches_plugin(operands[-1], here)
                or any(word.startswith(("-t", "--target")) for word in called))
    return True


def program(called, here):
    tool = runner(called[0]) if called else ""
    plain = [word for previous, word in itertools.pairwise(["", *called])
             if not REDIRECTION.match(word) and not REDIRECTION.fullmatch(previous)]
    script = next((word for previous, word in itertools.pairwise(plain)
                   if not word.startswith("-") and previous not in RUN_VALUED.get(tool, ())), "")
    letters = RUNNERS.get(tool, "")
    inline = bool(letters) and any(
        word.startswith(("--eval", "--print", "--command", "--init-command"))
        or any(short_flagged([word], letter) for letter in letters)
        or tool == "fish" and (short_flagged([word], "C") or len(name := word.split("=", 1)[0]) > 2
                               and any(option.startswith(name) for option in ("--command", "--init-command")))
        or tool == "node" and (word.lower().startswith("data:") or "=data:" in word.lower())
        for word in plain[1:])
    from_stdin = not script or os.path.normpath(os.path.join(here or "/", script)).lstrip("/").startswith(
        ("dev/", "proc/"))
    return script, inline, from_stdin


def program_words(part, here):
    called = invoked(argv(heading(part))[0])
    tool = runner(called[0]) if called else ""
    if tool == "awk" and sink_runs(called) or tool in PROGRAMS and any(program(called, here)[1:]):
        return PROGRAM_WORD.findall(part)
    return []


def expands(word):
    bare = PARAMETER.sub("", word)
    return "{" in bare and ("," in bare or ".." in bare)


def bounded(word):
    found = list(itertools.islice(braced(word), 257))
    if len(found) > 256:
        deny(UNREADABLE.format(what=f"{word}, past 256 brace alternatives"))
    return found


def brace_expanded(words):
    return shlex.join(alt for word in words for alts in [bounded(word)]
                      for alt in alts if alt or len(alts) == 1)


def search_operands(words):
    called = invoked(words)
    tool = called[0] if called else ""
    if tool not in ("grep", "egrep", "fgrep", "rg"):
        return words
    valued = SEARCH_VALUED["rg" if tool == "rg" else "grep"]
    head = list(itertools.takewhile(lambda word: word != "--", called[1:]))
    flags, positional = options(head, valued)
    positional += called[len(head) + 2:]
    explicit = any(name in ("-e", "-f", "--regexp", "--file", "--files", "--type-list")
                   for name, _ in flags) or any(
        not word.startswith("--") and len(word) > 2 and set("ef") & set(word[1:])
        for word in called[1:] if word.startswith("-"))
    kept = [word for name, value in flags if not (
        name in EXCLUDED_BY or name in GLOBBED_BY and value.startswith("!"))
            for word in (name, value) if word]
    return [*words[:len(words) - len(called) + 1], *kept, *positional[not explicit:]]


# @req> REQ-59919160@eEBU6tuB77Dq wxfbic
def judge_plugin_writes(pipelines, places, unquoted, cwd, running, bound):
    heres = {cwd}.union(*places)
    offenders = []
    for found in REDIRECT_TARGET.finditer(masked(unquoted)):
        target = unquoted[found.start(1):found.end(1)]
        if "&" in found.group() and re.fullmatch(r"[0-9]+-?|-", target):
            continue
        spelled = spellings(target, bound)
        if spelled is None or any(
                names_plugin(alt) or "$" in os.path.expandvars(alt) or "`" in alt
                or "" in heres and not os.path.isabs(os.path.expanduser(alt.strip()))
                or any(reaches_plugin(word, here) for word in tokens_of(alt) for here in heres)
                for alt in spelled):
            offenders.append((unquoted[found.start():found.end()],
                              any(plainly_plugin(alt, here) for alt in spelled or [target] for here in heres)))
    for pipeline, places_of in zip(pipelines, places):
        naming = [part for part, here in itertools.product(pipeline, places_of)
                  if names_plugin(heading(part)) or any(
                      reaches_plugin(word, here) for word in judged_words(heading(part), here))]
        for part, here in itertools.product(pipeline, places_of):
            said = heading(part)
            if writes_plugin(said[COMPOUND.match(masked(said)).end():], here, unquoted) or naming and (running or part not in naming and not (
                    READ.search(said) or GIT_READ.search(said)
                    or SINK.search(said) and not SINK_WRITES.search(said))):
                offenders.append((said.strip(), any(plainly_plugin(heading(other), place) for other, place
                                                    in itertools.product(pipeline, places_of))))
    if offenders:
        target, plain = max(offenders, key=lambda offender: offender[1])
        deny((PLUGIN_WRITE if plain else PLUGIN_UNRESOLVED).format(target=target))


def names_corpus(part, cwd, piped_in):
    if CORPUS_DIR.search(ESCAPE.sub("", part)) and not all(
            map(SCHEMAS_CALL.fullmatch, CALL_TEXT["said"])):
        return True
    said = heading(part)
    words = [*(GLUED_OPTION.sub("", word) for word in search_operands(tokens_of(said))),
             *program_words(part, cwd)]
    split = git_split(argv(said[COMPOUND.match(masked(said)).end():])[0])
    objects = split[3] if split and split[2] != "archive" else ()
    return any(CORPUS_DIR.search(word) or is_corpus_root(word) or reaches_corpus(word, cwd)
               or word not in objects and any(
                   is_corpus_root(piece) for piece in re.split("[:,]", word)
                   if piece.split() == [piece] or piece.startswith(("/", ".", "~", "$")))
               for word in words) or refuse_searching_corpus(said, cwd, piped_in)


# @req> REQ-54260750@MTrWbA9_HZWY ib6ckc
def refuse_searching_corpus(said, cwd, piped_in):
    words = argv(said)[0]
    called = invoked(words)
    tool = SEARCH_ALIASES.get(called[0], called[0]) if called else ""
    if tool == "git":
        return refuse_git_grep(said, words, cwd)
    if tool not in SEARCH_VALUED:
        return
    head = list(itertools.takewhile(lambda word: word != "--", called[1:]))
    flags, positional = options(head, SEARCH_VALUED[tool])
    positional += called[len(head) + 2:]
    named = {name for name, _ in flags}
    if named & set(NAMES_ONLY[tool]):
        return
    recursive = tool in ("rg", "ag") or tool == "ack" and not named & {"-n", "--no-recurse"} or (
        ("-d", "recurse") in flags or ("--directories", "recurse") in flags or any(
            re.match(r"-[^-ABCDdefm]*[rR]", word) or len(name) > 2 and any(
                full.startswith(name) for full in ("--recursive", "--dereference-recursive"))
            for word in head if word.startswith("-") for name in [word.partition("=")[0]]))
    if not recursive:
        return
    explicit = named & set(PATTERN_GIVEN[tool]) or tool in ("grep", "pcregrep") and (
        short_flagged(head, "e") or short_flagged(head, "f"))
    spoken_words, bare = tokens_of(said), tokens_of(masked(said))
    reads_stdin = piped_in or len(bare) == len(spoken_words) and any(
        re.match(r"0?<<", mask) or re.match(r"0?<(?![&(<])", mask) and source
        and not source.startswith("/dev/") for at, mask in enumerate(bare)
        for source in [spoken_words[at].lstrip("0<") or "".join(spoken_words[at + 1:at + 2])])
    default = ["."] if tool == "grep" or tool != "pcregrep" and not reads_stdin else []
    excluded = [value if name == "--exclude-dir" else value[1:] for name, value in flags
                if name == "--exclude-dir" or tool == "rg" and name in GLOBBED_BY and value.startswith("!")]
    refuse_searching(said, positional[not explicit:] or default, excluded, cwd, tool)


def refuse_git_grep(said, words, cwd):
    split = git_split(words)
    if not split or split[2] != "grep" or not cwd:
        return
    prefix, options_given, _, rest = split
    base = cwd
    for at, word in enumerate(options_given):
        name, eq, value = word.partition("=")
        value = value if eq else "".join(options_given[at + 1:at + 2])
        if name in ("-C", "--work-tree"):
            base = os.path.join(base, os.path.expanduser(value))
    if tree := next((word.split("=", 1)[1] for word in prefix if word.startswith("GIT_WORK_TREE=")), None):
        base = os.path.join(base, os.path.expanduser(tree))
    head = list(itertools.takewhile(lambda word: word != "--", rest))
    flags, positional = options(head, SEARCH_VALUED["git"])
    explicit = {name for name, _ in flags} & {"-e", "-f"}
    specs = [word for word in positional[not explicit:]
             if os.path.lexists(os.path.join(base, os.path.expanduser(word)))] + rest[len(head) + 1:]
    top = None
    paths, excluded = [], []
    for spec in specs:
        magic = PATHSPEC_MAGIC.match(spec)
        words_of, short, path = (magic[1] or "").split(","), magic[2] or "", spec[magic.end():]
        if "exclude" in words_of or set(short) & set("!^"):
            excluded.append(path)
            continue
        if "top" in words_of or "/" in short:
            top = top or git_sees(["rev-parse", "--show-toplevel"], (base, [], {})).strip()
            path = os.path.join(top, path)
        paths.append(path or ".")
    refuse_searching(said, paths or ["."], excluded, base, "git")


def refuse_searching(said, operands, excluded, cwd, tool):
    glob = " ".join(f"!{value}" for value in excluded if re.fullmatch(r"[^/\s,]+", value)
                    and fnmatch.fnmatchcase(CORPUS_ROOT_NAME, value))
    for operand in operands:
        for alt in bounded(os.path.expanduser(EXPANSION.sub("*", operand))):
            if not cwd and not os.path.isabs(alt):
                continue
            for path in matches(os.path.join(cwd, alt)) if GLOB_CHAR.search(alt) else [alt]:
                if root := searched_corpus({"path": path, "glob": glob}, cwd):
                    deny(SEARCHES_TREE.format(target=said.strip(), root=root,
                                              exclusion=TREE_EXCLUSIONS.get(tool, "")))


@functools.cache
def judge_shell(raw, cwd, stdin=(), parents=True, inherited=None, fed=(), passed=None):
    # @req+ REQ-22704490@u7IClIQOfStA ak47k7
    # @req> REQ-60587913@64oissmU4Xo2 tfgxej
    # @req> REQ-36282702@AWulwIzGtu9G qf6nfk
    CALL_TEXT["said"].setdefault(raw)
    if (spelled := ansi_c(raw)) != raw:
        judge_shell(spelled, cwd, stdin, True, inherited, fed, passed and ansi_c(passed))
    if parents and PARENT.search(unescaped(raw)):
        judge_shell(raw, cwd, stdin, False, inherited, fed, passed)
    cmd = flatten(unescaped(raw), parents)
    joins = []
    pipelines = scan(AMP_REDIRECT.sub(" ", cmd), joins)
    places = cwds(pipelines, joins, cwd)
    # @req> REQ-28910142@_orXQgdTjhXN wurmgi
    function_bodies(cmd)
    # @req> REQ-86738891@9LNvHbeCG7Wj ph4cui
    for pipeline, heres in zip(pipelines, places):
        for target, body in (pair for part in pipeline for pair in written_texts(part)):
            for here in heres:
                CALL_TEXT["written"].setdefault(
                    os.path.realpath(os.path.join(here, os.path.expanduser(target))), set()).add(body)
    assigned = assignments(pipelines)
    spliced = cmd.replace("\\\n", "")
    unquoted = QUOTED_REDIRECT.sub(r"\1\3", spliced)
    bound = (*bindings(pipelines, joins, inherited),
             {found[3] for found in QUOTED_REDIRECT.finditer(spliced) if found[2] == "'"})
    redirect = REDIRECT.search(masked(unquoted)) or next(
        (found for found in REDIRECT_TARGET.finditer(masked(unquoted))
         if any(CORPUS_DIR.search(word) or reaches_corpus(word, here)
                for target in [unquoted[found.start(1):found.end(1)]]
                for spelled in [target, *(spellings(target, bound) or ())]
                for word in tokens_of(spelled)
                for here in {cwd}.union(*places))), None)
    if redirect:
        deny(NOT_A_KNOWN_READ.format(target=unquoted[redirect.start():redirect.end()]))
    written = scan(AMP_REDIRECT.sub(" ", unescaped(raw)))
    running = next((heading(part).strip() for pipeline in written for part in pipeline
                    for words in [tokens_of(heading(part))]
                    if lists_files(words) or sink_runs(words)), None)
    if list(map(len, written)) != list(map(len, pipelines)):
        running = running or heading(raw).strip()
        written = pipelines
    sent = written if passed is None else scan(AMP_REDIRECT.sub(" ", unescaped(passed)))
    sent = sent if list(map(len, sent)) == list(map(len, pipelines)) else pipelines
    judge_plugin_writes(pipelines, places, unquoted, cwd, running, bound)
    for pipeline, heres, given in zip(pipelines, places, sent):
        for (at, part), here in itertools.product(enumerate(pipeline), heres):
            left()
            # @req> REQ-38681394@OH393HQiAa22 3aixwf
            files = (*fed, *piped_files(pipeline, at, here))
            invocation = heading(part)
            # @req> REQ-21901290@fc_rdI5ms5IC 5zrapb
            # @req> REQ-91051324@ljHcdWSG-nys 343uga
            # @req> REQ-70178381@2GE_TPwGTZKU vzfqst
            for spelled in resolved(invocation, assigned):
                judge_command(spelled, here, piped(stdin, pipeline, at), files)
            spanning = any(
                len(alternatives) > 256 or any(map(STDIN_ARGUMENTS.search, alternatives))
                for word in tokens_of(invocation)
                for alternatives in [list(itertools.islice(braced(word), 257))])
            judge_command(part if spanning else invocation, here, piped(stdin, pipeline, at), files,
                          given[at] if spanning else heading(given[at]))
            # @req> REQ-54260750@MTrWbA9_HZWY 37auve
            if CONTENT_READ.search(invocation) and names_corpus(invocation, here, at > 0):
                deny(DIRECT_READ.format(target=invocation.strip()))
        naming = [part for at, part in enumerate(pipeline)
                  if any(names_corpus(part, here, at > 0) for here in heres)]
        if not naming:
            continue
        whole = " ".join(pipeline)
        flag = SUBSHELL.search(whole) or OUTPUT_FLAG.search(whole)
        if flag:
            deny(NOT_A_KNOWN_READ.format(target=flag.group()))
        # @req> REQ-54260750@MTrWbA9_HZWY qrdgnw
        if running:
            deny(NOT_A_KNOWN_READ.format(target=running))
        for part in pipeline:
            if ((READ.search(part) and not READ_OUTPUT.search(part)) or GIT_READ.search(part) or TEST.match(part)
                    or only_lists(part)):
                continue
            sink = SINK.search(part)
            if (part not in naming and sink and not SINK_WRITES.search(part) and not (
                    sink[1] == "sort" and any(map(SORT_OUTPUT.match, tokens_of(part)[1:])))):
                continue
            deny(NOT_A_KNOWN_READ.format(target=heading(part).strip()))
    for pipeline, heres, given in zip(pipelines, places, sent):
        for (at, part), here in itertools.product(enumerate(pipeline), heres):
            for script, told in paired(nested(part), nested(given[at])):
                left()
                judge_shell(script, here, piped(stdin, pipeline, at), True, bound[:3], (
                    *fed, *piped_files(pipeline, at, here), *stdin_files(heading(part))), told)
            # @req> REQ-30013664@ijHTWP75cTcK drgnxz
            # @req> REQ-30003727@hxeWJAbWlac7 bmfk7x
            # @req> REQ-75564975@kR-BIGM3krAM durtvu
            # @req> REQ-38681394@OH393HQiAa22 zu5oul
            # @req> REQ-59919160@eEBU6tuB77Dq 42sb2r
            for script in printf_scripts(pipeline, at):
                judge_shell(script, here)
    # @req- ak47k7


def assignments(pipelines):
    assigned = {}
    for part in itertools.chain.from_iterable(pipelines):
        words = list(itertools.dropwhile(lambda word: word in SETTERS or word.startswith("-"),
                                         tokens_of(heading(part))))
        if words and all(ASSIGNMENT.match(word) for word in words):
            for word in words:
                name, _, value = word.partition("=")
                assigned.setdefault(name, set()).add(value)
    return assigned


def resolved(invocation, assigned):
    for name, values in assigned.items():
        named = re.compile(rf"\$(?:\{{{name}\}}|{name}(?!\w))")
        if named.search(invocation):
            for value in values:
                for spelled in (shlex.quote(value), value):
                    yield named.sub(spelled.replace("\\", "\\\\"), invocation)


def bindings(pipelines, joins, inherited):
    values, unknown, first, uses, opened = {}, set(), {}, {}, False
    for at, (pipeline, before, after) in enumerate(zip(pipelines, [";", *joins], joins)):
        sure = not opened and before in (";", "&") and after != "&" and len(pipeline) == 1
        for part in pipeline:
            said = heading(part)
            mask = masked(said)
            prefix = COMPOUND.match(mask).end()
            words = tokens_of(said)
            plain = words[1:] if words[:1] in (["export"], ["local"]) else words
            header = FOR_HEADER.fullmatch(mask)
            for name in USED.findall(part):
                uses.setdefault(name, at)
            if plain and len(pipeline) == 1 and all(map(ASSIGNMENT.match, plain)):
                given = [tuple(word.split("=", 1)) for word in plain]
            elif header:
                given = [(header[1], word) for word in tokens_of(said[header.end(1):])[1:]] or [
                    (header[1], "$")]
            else:
                given = []
                called = invoked(argv(said[prefix:])[0])
                tool = called[0] if called else ""
                setter = tool in NAME_SETTERS or tool in SETTING_FLAGS and any(
                    word.startswith(SETTING_FLAGS[tool]) for word in called[1:])
                if tool in CODE_RUNNERS or setter and (
                        any("$" in word or "`" in word for word in called[1:])
                        or tool in SETTERS and any(word.startswith("-") and "n" in word for word in called)):
                    return (), frozenset(), True
                if setter:
                    unknown.update(re.findall(r"[A-Za-z_]\w*", " ".join(called[1:])))
                unknown.update(name for found in ASSIGNED.finditer(part) for name in found.groups() if name)
                unknown.update(LOOP_NAME.findall(masked(part)))
            for name, value in given:
                if LITERAL_VALUE.fullmatch(value) and name != name.upper():
                    values.setdefault(name, set()).add(value)
                    first.setdefault(name, (at, sure))
                else:
                    unknown.add(name)
            opened = opened or bool(prefix)
    settled = {name: held for name, held in values.items() if name not in unknown
               and first[name][1] and uses.get(name, len(pipelines)) > first[name][0]}
    kept, hidden, blind = inherited or ((), frozenset(), False)
    unknown |= hidden | (values.keys() - settled.keys())
    return tuple((name, tuple(sorted(held))) for name, held in sorted({**dict(kept), **settled}.items())
                 if name not in unknown), frozenset(unknown), blind


def spellings(target, bound):
    held, unknown, opaque, singled = bound
    settled = dict(held)
    names = set(USED.findall(target))
    if names and opaque or names & unknown:
        return None
    pinned = sorted(names & settled.keys())
    if not pinned or "'" in target or "\\" in target or target in singled:
        return [target]
    spelled = [target]
    for name in pinned:
        if len(spelled) * len(settled[name]) > 256:
            deny(UNREADABLE.format(what=f"{target}, past 256 assigned values"))
        named = re.compile(rf"\$(?:\{{{name}\}}|{name}(?!\w))")
        spelled = [named.sub(lambda _, value=value: value, text) for text in spelled for value in settled[name]]
    return spelled


def ansi_c(raw):
    pieces, at = [], 0
    for found in ANSI_C.finditer(masked(raw)):
        if found[1] is not None and len(found[1]) % 2:
            text = raw[found.start(2) + 1:found.end() - 1]
            pieces += [raw[at:found.start(2) - 1], shlex.quote(ANSI_ESCAPE.sub(escaped, text))]
            at = found.end()
    return "".join(pieces) + raw[at:]


NAMED_ESCAPES = dict(zip("0abeEfnrtv\\'\"?", "\0\a\b\x1b\x1b\f\n\r\t\v\\'\"?"))


# @req> REQ-36282702@AWulwIzGtu9G qji6pg
def escaped(found):
    digits = next((group for group in found.groups() if group), None)
    return NAMED_ESCAPES.get(found[0][1:], found[0]) if digits is None else chr(
        int(digits, 8) & 255 if found[1] else min(int(digits, 16), sys.maxunicode))


def piped(stdin, pipeline, at):
    return (*stdin, *(text for part in pipeline[:at + 1] for text in feeds(part)))


@functools.cache
def feeds(part):
    said = heading(part)
    words, bare = tokens_of(said), tokens_of(masked(said))
    echoed = invoked(argv(said[COMPOUND.match(masked(said)).end():])[0])
    texts = [part[len(said):]]
    if echoed[:1] == ["echo"]:
        texts.append(" ".join(itertools.dropwhile(ECHO_FLAGS.fullmatch, echoed[1:])))
        # @req> REQ-36282702@AWulwIzGtu9G 54rflr
        if re.search("e[^E]*$", "".join(itertools.takewhile(ECHO_FLAGS.fullmatch, echoed[1:]))):
            texts[-1] = ECHO_ESCAPE.sub(
                lambda found: "" if found[0][1] == "c" else escaped(found), texts[-1]).replace("\0", "")
    for word, mask, following in zip(words, bare, [*words[1:], ""]):
        if (found := REDIRECTION.match(mask)) and found[0].endswith("<<<"):
            texts.append(word[found.end():] or following)
    return tuple(dict.fromkeys(alt for text in texts if text
                               for alt in (text, re.sub(r"\\([\\`$])", r"\1", text))))


# @req+ REQ-30013664@ijHTWP75cTcK f4nimu
# @req+ REQ-30003727@hxeWJAbWlac7 s43eix
# @req+ REQ-75564975@kR-BIGM3krAM 5chuse
# @req+ REQ-38681394@OH393HQiAa22 a4fsqa
# @req+ REQ-59919160@eEBU6tuB77Dq 3vzgg4
def printf_scripts(pipeline, at):
    if not reads_script(called_in(pipeline[at])):
        return []
    return [text for part in pipeline[:at] if (text := printf_output(called_in(part))) is not None]


def called_in(part):
    said = heading(part)
    return invoked(argv(said[COMPOUND.match(masked(said)).end():])[0])


def reads_script(called):
    return bool(called) and called[0] in SHELLS and not short_flagged(itertools.takewhile(
        lambda word: word != "--" and word.startswith(("-", "+")), called[1:]), "c")


def printf_output(called):
    tool, *rest = called or [""]
    ended = rest[:1] == ["--"]
    rest = rest[ended:]
    if (tool != "printf" or not rest or not ended and rest[0].startswith("-")
            or any(char in word for word in rest for char in "$`")
            or "\\" in rest[0].replace("\\n", "")):
        return None
    if set(re.findall(r"%(.?)", rest[0])) - {"s", "%"}:
        return None
    text = printf_text(called[1:])
    if len(text) > INPUT_LIMIT:
        deny(UNREADABLE.format(what=f"the script printf writes, past {INPUT_LIMIT} characters"))
    return text
# @req- 3vzgg4
# @req- a4fsqa
# @req- 5chuse
# @req- s43eix
# @req- f4nimu


def cwds(pipelines, joins, cwd):
    places, heres, start, anywhere = [], {cwd}, {cwd}, {cwd}
    # @req> REQ-75038049@zv2WExRPUXOy xsizlj
    CALL_TEXT["functions"].update(
        name for part in itertools.chain.from_iterable(pipelines)
        for found in FUNCTION.finditer(COMPOUND.match(masked(heading(part)))[0])
        for name in found.groups() if name)
    for pipeline, before, after in zip(pipelines, [";", *joins], joins):
        certain = before not in ("&&", "||")
        start = heres if certain else start
        places.append(sorted(heres))
        there, changed = moved(pipeline, heres, places)
        # @req+ REQ-75038049@zv2WExRPUXOy ohiazc
        settled = changed and certain and all(
            os.path.isdir(folder) and os.access(folder, os.X_OK) for folder in there)
        if after == "&":
            heres = start
        elif after == "&&":
            heres = there if changed and before != "||" else heres | there
        else:
            heres = there if settled else anywhere | heres | there
        words = tokens_of(heading(pipeline[-1]))
        plain = settled and len(places) == len(words) - 1 == 1 and LITERAL_VALUE.fullmatch(
            words[1]) and not words[1].startswith("-")
        anywhere = (heres if plain else anywhere | heres) if after == "&&" else heres
        # @req- ohiazc
        if len(heres) > CWD_LIMIT:
            deny(UNREADABLE.format(what=f"where the command runs, past {CWD_LIMIT} folders"))
    return places


def moved(pipeline, heres, places):
    said = heading(pipeline[-1])
    at = COMPOUND.match(masked(said)).end()
    words = argv(said[at:])[0]
    called = invoked(words)
    tool, *rest = (invoked(argv(" ".join(called[1:]))[0]) if called[:1] == ["eval"]
                   else called) or [""]
    # @req> REQ-75038049@zv2WExRPUXOy 5im45v
    if CALL_TEXT["functions"] & {tool, *words[:len(words) - len(called)]}:
        return heres | {""}, False
    if tool not in ("cd", "pushd", "popd"):
        return heres, False
    folder = next((word for word in rest if word == "-" or not word.startswith(
        "-" if tool == "cd" else ("-", "+"))), "~" if tool == "cd" else None)
    if tool == "popd" or folder is None:
        return heres.union(*places), False
    target = os.path.expanduser(folder)
    if tool == "cd" and (len(bounded(target)) > 1 or len(list(itertools.dropwhile(
            lambda word: word != "-" and word.startswith("-"), rest))) > 1):
        return heres | {""}, False
    there = {form if os.path.isabs(joined) and target != "-" and not target.startswith("~")
             and "$" not in target and "`" not in target and not GLOB_CHAR.search(spelled) else ""
             for spelled in bounded(target) for joined in (os.path.join(here, spelled) for here in heres)
             for form in {os.path.normpath(joined), os.path.realpath(joined)}}
    return there, not at and len(pipeline) == 1 and tool == "cd"


def citations(text):
    if "\0" in text:
        return Counter()
    # @req> REQ-38099593@mJ9vnM77-RdT mexsdk
    return Counter(line.strip() for line in text.removeprefix("\ufeff").split("\n")
                   if CITATION_LINE.match(line))


def edited(tool, args, cwd):
    target = Path(cwd, os.path.expanduser(args.get("file_path") or ""))
    try:
        before = target.read_bytes().decode().replace("\r\n", "\n") if target.is_file() else ""
    # @req> REQ-34113285@aeOOSSS1PQ72 wrpd34
    except UnicodeError:
        deny(NOT_UTF8.format(file=target))
    except OSError:
        deny(UNREADABLE.format(what=f"the file {target}"))
    if tool == "Write":
        return before, args.get("content", "")
    after = before
    for edit in args.get("edits") if tool == "MultiEdit" else [args]:
        old, new = edit.get("old_string", ""), edit.get("new_string", "")
        if not isinstance(old, str) or not isinstance(new, str):
            deny(UNREADABLE.format(what="the new_string field" if isinstance(old, str)
                                   else "the old_string field"))
        # @req> REQ-67599992@TMfnHY-C4hOv lh5igq
        if old and old not in after and any(
                CITATION_LINE.match(line) for text in (after, new)
                for line in text.removeprefix("\ufeff").split("\n")):
            deny(INEXACT.format(target=target))
        if not new and not old.endswith("\n") and old + "\n" in after:
            old += "\n"
        after = after.replace(old, new, -1 if edit.get("replace_all") else 1)
    return before, after


def notebook_edited(args, cwd):
    target = Path(cwd, os.path.expanduser(args.get("notebook_path") or ""))
    mode, new = args.get("edit_mode") or "replace", args.get("new_source", "")
    try:
        cells = json.loads(target.read_bytes()).get("cells") if target.is_file() else []
    except (OSError, ValueError, AttributeError):
        deny(UNREADABLE.format(what=f"the notebook {target}"))
    if not isinstance(new, str) or not isinstance(cells, list):
        deny(UNREADABLE.format(what=f"the cells of {target}" if isinstance(new, str)
                               else "the new_source field"))
    index = re.fullmatch(r"cell-(\d+)", str(args.get("cell_id")))
    held = next((cell for cell in cells if isinstance(cell, dict)
                 and cell.get("id") == args.get("cell_id")), None)
    if held is None and index and int(index[1]) < len(cells):
        held = cells[int(index[1])]
    if mode == "insert":
        held = {}
    if not isinstance(held, dict):
        deny(UNREADABLE.format(what=f"cell {args.get('cell_id')} of {target}"))
    source = held.get("source", "")
    before = "".join(map(str, source)) if isinstance(source, list) else str(source)
    return before, "" if mode == "delete" else new


# @req> REQ-38099593@mJ9vnM77-RdT 3yvytz
def judge_citation_edit(tool, args, cwd):
    if tool not in ("NotebookEdit", "Edit", "MultiEdit", "Write") or not inside_project(Path(
            cwd, os.path.expanduser(args.get(
                "notebook_path" if tool == "NotebookEdit" else "file_path") or ""))):
        return
    if tool == "NotebookEdit":
        before, after = notebook_edited(args, cwd)
    else:
        before, after = edited(tool, args, cwd)
    if not isinstance(after, str):
        deny(UNREADABLE.format(what="the content field"))
    if citations(before) != citations(after):
        deny(f"{HAND_CITATION}\nIn {args.get('file_path') or args.get('notebook_path')}.")


def reqctl_json(args, here):
    try:
        done = subprocess.run(
            ["reqctl", "--json", *args], cwd=here, capture_output=True, check=False,
            timeout=max(DEADLINE - time.monotonic(), 0.001),
            env={**os.environ, "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.fsmonitor",
                 "GIT_CONFIG_VALUE_0": "false"})
        return json.loads(done.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def code_base(target):
    held = [up for up in [target, *target.parents] if (up / ".git").exists()]
    return next((up for up in held if (up / "requirements").is_dir()), held[0] if held else None)


# @req> REQ-97212636@WESMQpogO3Mc 5hyq4i
def governed(statement):
    criteria = statement.get("acceptance_criteria") or []
    value = statement.get("value")
    return "\n".join([
        f"{statement['uid']}: {statement.get('text') or ''}".rstrip(),
        *(f"  given {c.get('given')} / when {c.get('when')} / then {c.get('then')}"
          for c in criteria if isinstance(c, dict)),
        *([f"  value {', '.join(map(str, value)) if isinstance(value, list) else value}"
           + (f" {statement['unit']}" if statement.get("unit") else "")]
          if value is not None else [])])


# @req> REQ-97212636@WESMQpogO3Mc 7mtqnh
def governing(tool, args, cwd):
    if tool not in ("Edit", "MultiEdit", "Write", "NotebookEdit"):
        return None
    before, after = (notebook_edited(args, cwd) if tool == "NotebookEdit"
                     else edited(tool, args, cwd))
    if not citations(before.removeprefix("\ufeff")):
        return None
    target = Path(cwd, os.path.expanduser(args.get("file_path") or args.get("notebook_path") or "")
                  ).resolve()
    root = code_base(target)
    trusted = root is not None and root == code_base(
        Path(os.environ.get("CLAUDE_PROJECT_DIR") or cwd).resolve())
    traced = reqctl_json(["trace"], target.parent) if trusted else None
    relative = target.relative_to(root).as_posix() if trusted else ""
    cited = ([c for c in traced["citations"] if isinstance(c, dict) and c.get("path") == relative]
             if isinstance(traced, dict) and isinstance(traced.get("citations"), list) else None)
    if cited is None or not all(
            isinstance(c.get("address"), str) and isinstance(c.get("lines"), list)
            and isinstance(c.get("open"), int) and isinstance(c.get("close"), int) for c in cited):
        return (f"{target} holds statement citations, and the statements they name could not be "
                "shown -- run reqctl trace, then reqctl context UID")
    old, new = before.split("\n"), after.replace("\r\n", "\n").split("\n")
    head = next((at for at, (was, now) in enumerate(zip(old, new)) if was != now),
                min(len(old), len(new)))
    tail = next((at for at, (was, now) in enumerate(zip(old[head:][::-1], new[head:][::-1]))
                 if was != now), min(len(old), len(new)) - head)
    changed, inserted = set(), set()
    for op, first, last, _, _ in difflib.SequenceMatcher(
            None, old[head:len(old) - tail], new[head:len(new) - tail]).get_opcodes():
        if op == "insert":
            inserted.add(head + first + 1)
        elif op != "equal":
            changed.update(range(head + first + 1, head + last + 1))
    addresses = list(dict.fromkeys(
        c["address"] for c in cited
        if changed & set(c["lines"]) or any(c["open"] < at <= c["close"] for at in inserted)))
    if not addresses:
        return None
    found = reqctl_json(["context", *dict.fromkeys(a.partition(".")[0] for a in addresses)],
                        target.parent)
    held = {s.get("uid"): s for s in (found if isinstance(found, list) else [found])
            if isinstance(s, dict) and "kind" in s}
    shown = []
    for address in addresses:
        uid, _, entry = address.partition(".")
        statement = held.get(uid) or {"uid": uid, "text": "not readable through reqctl context"}
        fields = (statement.get("entries") or {}).get(entry) if entry else None
        shown.append(governed(statement) + (f"\n  entry {entry}: {json.dumps(fields)}"
                                            if entry else ""))
    return (f"This edit changes lines of {relative} that statement citations cover. "
            "Read the code against what they name:\n" + "\n".join(shown))


def printf_text(rest):
    rest = rest[rest[:1] == ["--"]:] or [""]
    pieces = re.split(r"%[-+ #0]*[\d.]*([A-Za-z%])", ANSI_ESCAPE.sub(escaped, rest[0]))
    queue, taken = iter(rest[1:]), len([kind for kind in pieces[1::2] if kind != "%"])
    return "".join(piece if at % 2 == 0 else "%" if piece == "%"
                   else ANSI_ESCAPE.sub(escaped, re.sub(r"\\0(?=[0-7]{3})", r"\\", next(queue, ""))) if piece == "b"
                   else next(queue, "")[:1 if piece == "c" else None]
                   for _ in range(-(-len(rest[1:]) // taken) if taken and rest[1:] else 1)
                   for at, piece in enumerate(pieces))


# @req> REQ-38099593@mJ9vnM77-RdT x6u2oq
def lettered(rest, letter):
    return short_flagged(rest, letter) or any(word.startswith("--" + letter) for word in rest)


def classed(text, put=str):
    return re.sub(r"\[:(\w+):\]", lambda found: "".join(
        put(char) for char in map(chr, range(128)) if CLASSES.get(found[1], str)(char)), text)


# @req> REQ-38099593@mJ9vnM77-RdT lqaqvu
def translated(text, rest):
    sets = [re.sub(r"(?s)(.)-(.)", lambda found: "".join(map(chr, range(ord(found[1]), ord(found[2]) + 1)[:256])),
                   classed(ANSI_ESCAPE.sub(escaped, word))) for word in rest if word == "-" or not word.startswith("-")]
    if lettered(rest, "c") or short_flagged(rest, "C"):
        sets = ["".join({*text}.difference("\0", *sets[:1])), *(word[-1:] for word in sets[1:])]
    source, target = (sets * 2 or ["", ""])[:2]
    text = text.translate(dict.fromkeys(map(ord, source)) if lettered(rest, "d") else dict(
        zip(map(ord, source), target.ljust(len(source), target[-1:] or " "))))
    return re.sub(rf"([{re.escape(sets[-1])}])\1+", r"\1", text) if sets and sets[-1] and lettered(rest, "s") else text


# @req+ REQ-38099593@mJ9vnM77-RdT vy7wyl
@functools.cache
def unpacked(text):
    return b"".join(base64.b64decode(piece[:len(piece) - (len(piece) % 4 == 1)] + "=" * (-len(piece) % 4))
                    for piece in re.split("=+", re.sub(r"[^A-Za-z0-9+/=]", "", text))).decode(errors="replace")
# @req- vy7wyl


# @req+ REQ-38099593@mJ9vnM77-RdT bt47ui
SUBSTITUTES = re.compile(
    r"(?<![A-Za-z_])(s|y|tr)([^A-Za-z0-9\s\\])((?:\\.|(?!\2|\\).)*)\2((?:\\.|(?!\2|\\).)*)\2([A-Za-z]*([0-9]{0,4})[A-Za-z]*)",
    re.DOTALL)
PUT_BACK = re.compile(r"\\([1-9&])|\$([1-9&])|&")
PRECISION = re.compile(r"%[-+ #0]*\d*(\.\d*)?([A-Za-z%])")


def substitute(line, pattern, put, flags, nth):
    met = itertools.count(1)

    def put_in(found):
        at = next(met)
        if at != nth and not (at > nth and "g" in flags):
            return found[0]
        return ANSI_ESCAPE.sub(escaped, PUT_BACK.sub(lambda mark: "&" if mark[1] == "&" else found[
            int((mark[1] or mark[2] or "0").replace("&", "0"))] or "", put))
    return re.sub(pattern, put_in, line, flags=re.IGNORECASE if "i" in flags.lower() else 0)


def rewritten(text, rest):
    if {*OPENER} - {*text, *ANSI_ESCAPE.sub(escaped, " ".join(rest))}:
        return text
    signal.signal(signal.SIGALRM, lambda *_: deny(UNREADABLE.format(what="what sed or perl writes, in time")))
    signal.setitimer(signal.ITIMER_REAL, min(SEARCH_SECONDS, left()))
    for script in rest:
        for kind, edge, pattern, put, flags, nth in SUBSTITUTES.findall(script):
            if kind != "s":
                text = text.translate(dict(zip(map(ord, pattern), ANSI_ESCAPE.sub(escaped, put))))
                continue
            plain = classed(pattern if lettered(rest, "E") or short_flagged(rest, "r") else re.sub(
                r"(\\?)([(){}+?|])", lambda found: found[2] if found[1] else "\\" + found[2], pattern), re.escape)
            with contextlib.suppress(re.error, IndexError, OverflowError):
                text = "".join(substitute(piece, plain, put if edge == "&" else put.replace("\\" + edge, edge), flags,
                                          int(nth or 1))
                               if piece not in ("", "\n", "\0") else piece
                               for piece in re.split("([\n\0])", text))
    signal.setitimer(signal.ITIMER_REAL, 0)
    return text


def shortened(rest):
    rest = rest[rest[:1] == ["--"]:]
    kinds = [found for found in PRECISION.findall("".join(rest[:1])) if found[1] != "%"]
    return [*rest[:1], *(word[:int(size[1:] or 0)] if size and kind in "sb" else word
                         for word, (size, kind) in zip(rest[1:], itertools.cycle(kinds)))] if kinds else rest


CHANGES = {"tr": translated, "sed": rewritten, "perl": lambda text, rest: rewritten(text, ["-E", *rest]),
           "base64": lambda text, rest: "\0".join(map(unpacked, text.split("\0"))) if lettered(rest, "d") else text}
# @req- bt47ui


def built_texts(raw, kept):
    assigned, flowing, read, stream, joins = {}, "", 0, "", []
    filled = functools.partial(
        re.sub, r"\$(?:\{(\w+)\}|(\w+))", lambda found: assigned.get(found[1] or found[2], found[0]))
    for pipeline, before in zip(scan(raw, joins), [";", *joins]):
        out, stream = (stream, "") if BLOCK_ENDS.match(pipeline[0]) else ("", stream)
        for part in pipeline:
            said = filled(part)
            read += len(said)
            if len(said) > INPUT_LIMIT or len(flowing) + len(stream) + read > 10 * INPUT_LIMIT:
                deny(UNREADABLE.format(what=f"the text the call builds, past {INPUT_LIMIT} characters in one command "
                                            f"or {10 * INPUT_LIMIT} in all"))
            for name, values in assignments([[re.sub(
                    r"\$(\w+)", r"${\1}", part[COMPOUND.match(masked(heading(part))).end():])]]).items():
                if kept == "last" or (name not in assigned if kept == "first" else before not in ("&&", "||")):
                    assigned[name] = filled(max(values))
            tool, *rest = called_in(ansi_c(said)) or [""]
            spoken = printf_text(shortened(rest)) if tool == "printf" else ANSI_ESCAPE.sub(escaped, " ".join(rest))
            made = "\0".join((*feeds(said), spoken))
            flowing += "\0" + made
            if said.lstrip().startswith("("):
                out = "".join([*built_texts("".join(groups(said)[:1]), kept)][-1:])
            if tool in ("echo", "printf"):
                out = spoken if tool == "printf" else " ".join(
                    itertools.dropwhile(ECHO_FLAGS.fullmatch, rest)) + "\n" * (not short_flagged(rest[:1], "n"))
            if change := CHANGES.get(tool):
                out = change(out, rest)
                flowing = change(flowing, rest)
                made = flowing + "\0" + out
            yield made
        stream += out
        yield stream


# @req> REQ-38099593@mJ9vnM77-RdT cebvfg
def judge_citation_shell(raw, cwd):
    cmd = unescaped(raw)
    held = set()
    if not names_citation(cmd) and not any(
            re.search(OPENER + r"\b", text) for said in CALL_TEXT["said"]
            for kept in ("last", "first", "sure")[:3 if "$" in said else 1] for text in built_texts(said, kept)):
        held = held_citation_names(cwd) & set(NAME.findall(cmd.translate(UNQUOTED)))
        if not held:
            return
    joins = []
    pipelines = scan(QUIET_REDIRECT.sub(" ", cmd), joins)
    for part, heres in ((part, heres) for pipeline, heres in zip(pipelines, cwds(pipelines, joins, cwd))
                        if not held or held & set(NAME.findall(" ".join(pipeline).translate(UNQUOTED)))
                        for part in pipeline):
        words = tokens_of(part)
        said = words[:1] in (["echo"], ["printf"]) or not held and all(
            ASSIGNMENT.match(word) and not word.startswith(("HOME=", "CDPATH=", "PATH=")) for word in words)
        found = unreadable(re.sub(r"\$(?:\{\w+\}|\w+)", "x", part) if said else part)
        if found:
            deny(UNREAD_COMMAND.format(found=found))
        outside = ">" in masked(part) and written_outside(part, heres, HOME_MOVED.search(cmd))
        if not outside and ">" in masked(part) or OUTPUT_FLAG.search(part.translate(UNQUOTED)):
            deny(f"{HAND_CITATION}\nIn {part.strip()}")
        tool, flag = searched(part)
        if flag:
            deny(f"{tool} {flag} in a command naming a statement citation "
                 f"blocked: such a command may only read.\nSearch without {flag}.")
        git = GIT_READ.search(part)
        if outside or tool or said or (git and git["read"]) or leaves_files(words):
            continue
        deny(NOT_A_READ.format(tool=words[0]))


HOME_MOVED = re.compile(r"(?<![\w${])HOME(?!\w)")


def leaves_files(words):
    return only_reads(words) or words[:1] == ["base64"] and not lettered(words, "o") or (
        words[:1] == ["sed"] and not sink_runs(words))


def written_outside(part, heres, home_moved):
    targets = [word for found in REDIRECT_TARGET.finditer(masked(part))
               for word in tokens_of(part[found.start(1):found.end(1)])]
    return bool(targets) and leaves_files(argv(part)[0]) and all(
        here and not GLOB_CHAR.search(target) and not target.startswith("~") and "$" not in target
        and (os.path.isabs(target) or not home_moved)
        and not inside_project(os.path.join(here, target))
        for target in targets for here in heres)


def held_citation_names(cwd):
    try:
        done = subprocess.run(
            ["git", "--no-optional-locks", "-C", cwd, "-c", "core.fsmonitor=false", "grep", "-h", "-I",
             "--untracked", "--no-color", "-E", "-e", "@req[+>-]", "--", ":/"],
            capture_output=True, text=True, errors="replace", timeout=min(15, left()), check=False,
            env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        done = None
    if done is None or done.returncode not in (0, 1):
        if done and done.returncode == 128 and "not a git repository" in done.stderr:
            return set()
        deny(UNREADABLE.format(what=f"the statement citations held under {cwd}"))
    return {name for line in done.stdout.splitlines() if CITATION_LINE.match(line)
            for found in CITED_NAMES.finditer(line) for name in found.groups() if name}


# @req+ REQ-39866281@m1VRfTQmU3Dg urk42q
OVERWRITES_UNNAMED = (
    "{what} blocked: it overwrites files it does not name in {folder}, which holds {held}.\n"
    "Name each file to restore or copy, or write into a folder that holds neither the "
    "requirements corpus nor the reqctl plugin's own folder."
)
CP_VALUED = ("-t", "--target-directory", "-S", "--suffix")
RSYNC_VALUED = (
    "-B", "-e", "-f", "-M", "-T", "-@", "--address", "--backup-dir", "--block-size", "--bwlimit", "--cc",
    "--checksum-choice", "--checksum-seed", "--chmod", "--chown", "--compare-dest", "--compress-choice",
    "--compress-level", "--confine-root", "--contimeout", "--copy-as", "--copy-dest", "--debug",
    "--early-input", "--exclude", "--exclude-from", "--files-from", "--filter", "--groupmap", "--iconv",
    "--include", "--include-from", "--info", "--link-dest", "--log-file", "--log-file-format", "--max-alloc",
    "--max-delete", "--max-size", "--min-size", "--modify-window", "--only-write-batch", "--out-format",
    "--outbuf", "--partial-dir", "--password-file", "--port", "--protocol", "--read-batch",
    "--remote-option", "--rsh", "--rsync-path", "--skip-compress", "--sockopts", "--stderr", "--stop-after",
    "--stop-at", "--suffix", "--temp-dir", "--timeout", "--usermap", "--write-batch", "--zc", "--zl")
TAR_VALUED = (
    "-b", "-C", "-f", "-F", "-g", "-H", "-I", "-K", "-L", "-N", "-T", "-V", "-X", "--add-file", "--after-date",
    "--blocking-factor", "--checkpoint-action", "--directory", "--exclude", "--exclude-from", "--exclude-ignore",
    "--exclude-ignore-recursive", "--exclude-tag", "--exclude-tag-all", "--exclude-tag-under", "--file",
    "--files-from", "--format", "--group", "--group-map", "--hole-detection", "--index-file",
    "--info-script", "--label", "--level", "--listed-incremental", "--mode", "--mtime",
    "--new-volume-script", "--newer", "--newer-mtime", "--no-quote-chars", "--owner", "--owner-map",
    "--pax-option", "--quote-chars", "--quoting-style", "--record-size", "--rmt-command", "--rsh-command",
    "--sort", "--sparse-version", "--starting-file", "--strip-components", "--suffix", "--tape-length",
    "--to-command", "--transform", "--use-compress-program", "--volno-file", "--warning",
    "--xattrs-exclude", "--xattrs-include", "--xform")
VALUELESS = ("--checkpoint", "--list", "--sparse", "--xattrs")
HANDS_ON = ("chronic", "fakeroot", "flock", "ltrace", "strace", "unbuffer")
ELSEWHERE = ("docker", "kubectl", "podman", "ssh")
RESTORE_VALUED = ("-b", "-B", "--orphan", "--conflict", "-s", "--source", "--pathspec-from-file")
PATHSPEC_MAGIC = re.compile(r"(?::(?:\(([^)]*)\)|([/!^]*):?))?")
ROAMS = re.compile(r"(?<![\w-])(?:cd|pushd|popd)(?![\w-])")
UNSETTLES = re.compile(r"(?<![\w-])(?:read|readarray|mapfile|getopts|unset|let|eval|source|printf\s+-v)(?![\w-])|\w\+=")
BLOCK_ENDS = re.compile(r"\s*(?:fi|done|esac|else|elif|\})(?!\S)")
WORKING_FOLDER = re.compile(r"\$(?:PWD(?!\w)|\{PWD\}|\(pwd\))|`pwd`|^~\+(?=/|$)")


def spread(words, valued, shortens=True):
    found, operands, rest = [], [], iter(words)
    for word in rest:
        if word == "--":
            operands += rest
        elif word.startswith("--"):
            name, given, value = word.partition("=")
            name = name if name in (*valued, *VALUELESS) or not shortens else next(
                (full for full in valued if full.startswith(name)), name)
            found.append((name, value if given or name not in valued else next(rest, "")))
        elif word.startswith("-") and word != "-":
            for at, letter in enumerate(word[1:], 2):
                takes = f"-{letter}" in valued
                found.append((f"-{letter}", (word[at:] or next(rest, "")) if takes else ""))
                if takes:
                    break
        else:
            operands.append(word)
    return found, operands


def unglobbed(path):
    kept = "/".join(itertools.takewhile(lambda part: not GLOB_CHAR.search(part), path.split("/")))
    return kept or "/" * path.startswith("/")


def cp_into(args, fed, base, _):
    flags, operands = spread(args, CP_VALUED)
    held = dict(flags)
    if switched(flags, "--no-clobber", "n") or held.get("--update", "").startswith("none"):
        return []
    into = held.get("-t", held.get("--target-directory"))
    sources, folder = (operands[:-1], "".join(operands[-1:])) if into is None else (operands, into)
    whole = switched(flags, "--no-target-directory", "T") or not os.path.isdir(os.path.join(base, folder))
    tails = [source.strip("/") if switched(flags, "--parents") else os.path.basename(source.rstrip("/"))
             for source in sources or ["*"] * fed]
    deep = flagged(flags, "-r", "-R", "-a", "--recursive", "--archive")
    return [folder if whole or GLOB_CHAR.search(tail) or tail == ".." else os.path.join(folder, tail)
            for tail in tails if deep or GLOB_CHAR.search(tail)]


def rsync_into(args, fed, *_):
    flags, operands = spread(args, RSYNC_VALUED, False)
    folder = "".join(operands[-1:])
    if re.match("[^/]*:", folder) or switched(flags, "--dry-run", "n") or switched(flags, "--list-only") or (
            switched(flags, "--ignore-existing") and not any(name.startswith("--del") for name, _ in flags)):
        return []
    if "--files-from" in dict(flags):
        return [folder]
    tails = [re.sub(r"^.*?/\./|^rsync:.*|^[^/]*::.*|^[^/]*:", "", source).strip("/") if switched(flags, "--relative", "R")
             else re.split("[/:]", source)[-1] for source in operands[:-1] or ["*"] * fed]
    deep = flagged(flags, "-r", "-a", "-d", "--recursive", "--archive", "--dirs")
    return [folder if GLOB_CHAR.search(tail) or tail == ".." else os.path.join(folder, tail)
            for tail in tails if deep or GLOB_CHAR.search(tail)]


def tar_into(args, fed, *_):
    if args and not args[0].startswith("-"):
        given = iter(args[1:])
        args = [*(f"-{letter}" + (next(given, "") if f"-{letter}" in TAR_VALUED else "") for letter in args[0]),
                *given]
    flags, members = spread(args, TAR_VALUED)
    if not flagged(flags, "-x", "--extract", "--get") or flagged(
            flags, "-k", "-O", "--keep-old-files", "--skip-old-files", "--to-stdout"):
        return []
    held = dict(flags)
    folder = os.path.join("", *(value for name, value in flags if name in ("-C", "--directory")))
    if "--one-top-level" in held:
        archive = os.path.basename(held.get("-f", held.get("--file", "")))
        folder = os.path.join(folder, held["--one-top-level"] or re.sub(r"\.(?:tar(?:\.\w+)?|t\w+)$", "", archive))
    stripped = held.get("--strip-components", "0")
    if fed or not members or not stripped.isdigit() or {
            "-T", "--files-from", "--transform", "--xform"} & held.keys():
        return [folder]
    return [os.path.join(folder, *unglobbed(member).split("/")[int(stripped):]) for member in members]


def unzip_into(args, fed, *_):
    flags, operands = spread(args, ("-d", "-P"))
    if not (operands or fed) or any(switched(flags, "", letter) for letter in "chlnptvzTZ"):
        return []
    members = spread(itertools.takewhile(lambda word: word != "-x", args), ("-d", "-P"))[1][1:]
    return [os.path.join(dict(flags).get("-d", ""), (
        unglobbed(member) if not switched(flags, "", "j") else "" if GLOB_CHAR.search(member)
        else os.path.basename(member))) for member in members or [""]]


def checkout_into(args, fed, base, top):
    ended = args.index("--") if "--" in args else len(args)
    flags, named = spread(args[:ended], RESTORE_VALUED)
    if not named or ended == len(args) and os.path.lexists(os.path.join(base, named[0])):
        return []
    return specs_into([*named[1:], *args[ended + 1:]], flags, base, top, fed)


def restore_into(args, fed, base, top):
    flags, named = spread(args, RESTORE_VALUED)
    if not {"-s", "--source"} & dict(flags).keys() or (
            switched(flags, "--staged", "S") and not switched(flags, "--worktree", "W")):
        return []
    return specs_into(named, flags, base, top, fed)


def specs_into(specs, flags, base, top, fed):
    if fed or "--pathspec-from-file" in dict(flags):
        specs = [*specs, "."]
    folders = []
    for spec in specs:
        magic = PATHSPEC_MAGIC.match(spec)
        words, signs = (magic[1] or "").split(","), magic[2] or ""
        if "exclude" not in words and not {*signs} & {*"!^"}:
            folders.append(os.path.join(top if "top" in words or "/" in signs else base,
                                        "" if "icase" in words else unglobbed(spec[magic.end():])))
    return folders or [top] * bool(specs)


def read_tree_into(args, _, __, top):
    flags = spread(args, LOSING_VALUED["read-tree"])[0]
    return [os.path.join(top, dict(flags).get("--prefix", ""))] if switched(flags, "", "u") and not switched(
        flags, "--dry-run", "n") else []


def checkout_index_into(args, fed, base, top):
    flags = spread(args, LOSING_VALUED["checkout-index"])[0]
    if not switched(flags, "--force", "f") or switched(flags, "--temp") or ("--stage", "all") in flags or not (
            fed or switched(flags, "--all", "a") or switched(flags, "--stdin")):
        return []
    prefix = dict(flags).get("--prefix")
    return [base if prefix is None else os.path.dirname(os.path.join(top, prefix))]


# @req+ overwrite_commands@bjH8Xoo8s4Hu 5rbwyi
OVERWRITERS = ("cp", "rsync", "tar", "unzip")
GIT_OVERWRITERS = ("checkout", "checkout-index", "read-tree", "restore")
# @req- 5rbwyi
INTO = dict(zip(OVERWRITERS, (cp_into, rsync_into, tar_into, unzip_into)))
GIT_INTO = dict(zip(GIT_OVERWRITERS, (checkout_into, checkout_index_into, read_tree_into, restore_into)))


SEARCH_SECONDS = 5


@functools.cache
def protected_within(folder):
    if PLUGIN_ROOT.is_relative_to(folder):
        return "the reqctl plugin's own folder"
    ends = min(time.monotonic() + SEARCH_SECONDS, DEADLINE - 2 * SEARCH_SECONDS)
    for base, folders, files in os.walk(folder):
        if os.path.basename(base) == CORPUS_ROOT_NAME and {*folders, *files} & {*CORPUS_ENTRIES, "schemas"}:
            return f"the requirements corpus at {base}"
        if time.monotonic() > ends:
            return f"more folders than the guard searches for a requirements corpus in {SEARCH_SECONDS} seconds"
        folders[:] = sorted({*folders} - {".git"}, key=lambda name: name != CORPUS_ROOT_NAME)
    return None


def refuse_overwriting_unnamed(words, here):
    begins = len(words) - len(invoked(words))
    if os.path.basename("".join(words[begins:begins + 1])) in HANDS_ON:
        for at, word in enumerate(words[begins + 1:], begins + 1):
            wraps = ASSIGNMENT.match(word) or os.path.basename(word) in WRAPPERS
            if wraps or os.path.basename(word) in (*INTO, "git"):
                refuse_overwriting_unnamed([*words[:begins], *words[at:]], here)
            if wraps:
                break
        return
    begins = next((at for at, (before, word) in enumerate(itertools.pairwise(words[:begins]), 1)
                   if before.startswith("-") and os.path.basename(word) in INTO), begins)
    prefix, called, split = words[:begins], words[begins:], git_split(words)
    into = GIT_INTO.get(split[2]) if split else INTO.get(os.path.basename("".join(called[:1])))
    outer = next((word for before, word in itertools.pairwise(["", *prefix]) if not before.startswith("-") and not (
        word.startswith("-") or ASSIGNMENT.match(word) or os.path.basename(word) in WRAPPERS)), "")
    if not into or os.path.basename(outer) in ELSEWHERE:
        return
    moved = dict(spread(prefix, ("-C", "-D", "--chdir"))[0])
    here = os.path.join(here, os.path.expanduser(moved.get("--chdir", moved.get("-C", moved.get("-D", "")))))
    args = [os.path.expanduser(os.path.expandvars(WORKING_FOLDER.sub(lambda _: here or "$PWD", alt)))
            for word in (split[3] if split else called[1:]) for alt in bounded(word)]
    fed = "xargs" in map(os.path.basename, prefix)
    base = top = here
    if split:
        if not into(args, fed, os.devnull, os.devnull):
            return
        place = located(words, here)
        top =(git_reads(["rev-parse", "--show-toplevel"], place) or "").removesuffix("\n")
        if not top:
            return
        base = os.path.join(here, *(value for flag, value in itertools.pairwise(place[1]) if flag == "-C"))
        base = base if Path(os.path.realpath(base)).is_relative_to(os.path.realpath(top)) else top
    for alt in (alt for path in into(args, fed, base, top) for alt in shell_spelled(path, base)):
        if split and re.search("[$`]", alt):
            continue
        folder = os.path.join(base, alt)
        if not os.path.isabs(folder) or not split and re.search("[$`]|/~", folder):
            deny(PLUGIN_UNRESOLVED.format(target=shlex.join(words)))
        folder = os.path.realpath(folder)
        if held := protected_within(folder):
            deny(OVERWRITES_UNNAMED.format(what=shlex.join(words), folder=folder, held=held))


def likely_places(pipelines, joins, cwd):
    made, entered, lost, kept, places = set(), set(), False, [], cwds(pipelines, joins, cwd)
    for pipeline, heres, after, before in zip(pipelines, places, [*places[1:], []], [";", *joins]):
        entered = set() if BLOCK_ENDS.match(pipeline[0]) or called_in(pipeline[0])[:1] == ["popd"] else entered
        kept.append([here for here in heres if here in made or here in entered] or [
            here for here in heres if here or lost] or heres)
        for part, called in zip(pipeline, map(called_in, pipeline)):
            named = {os.path.normpath(os.path.join(here, os.path.expanduser(word)))
                     for word, here in itertools.product(called[1:], filter(None, heres))}
            lost = lost or "" in after and (called[:1] in (["cd"], ["pushd"], ["eval"]) or any(
                map(ROAMS.search, CALL_TEXT["bodies"].get("".join(called[:1]), ()))))
            if called[:1] in (["cd"], ["pushd"]):
                entered |= named if called[0] == "pushd" or COMPOUND.match(masked(heading(part))).end() else set()
            elif called and before not in ("&&", "||") and called[0] not in (*WRITES_NOTHING, "[", "[[", "rm", "rmdir"):
                made |= {path for path in named if not os.path.isdir(path)}
    return kept


@functools.cache
def judge_overwrites(text, cwd, known=(), calling=()):
    joins = []
    pipelines = scan(AMP_REDIRECT.sub(" ", unescaped(text)), joins)
    assigned = assignments(pipelines)
    looped = [(header[1], tokens_of(said[header.end(1):])[1:]) for said in map(heading, itertools.chain(*pipelines))
              if (header := FOR_HEADER.fullmatch(masked(said)))]
    for name, values in (*known, *looped):
        assigned.setdefault(name, set()).update(values)
    for name in assigned if UNSETTLES.search(text) else assignments(
            pipeline for pipeline, before in zip(pipelines, [";", *joins]) if before in ("&&", "||")):
        assigned[name].add("$")
    known = tuple((name, tuple(sorted(values))) for name, values in assigned.items())
    settled = {name: values[0] for name, values in known if len(values) == 1 and LITERAL_VALUE.fullmatch(values[0])}
    pipelines = [[re.sub(r"\$(?:\{(\w+)\}|(\w+))", lambda found: settled.get(found[1] or found[2], found[0]), part)
                  for part in pipeline] for pipeline in pipelines]
    for pipeline, heres in zip(pipelines, likely_places(pipelines, joins, cwd)):
        for (at, part), here in itertools.product(enumerate(pipeline), heres):
            left()
            said = heading(part)
            words = argv(said)[0]
            for spelled in dict.fromkeys((said, *resolved(said, {
                    name: assigned[name] for name in assigned.keys() - settled.keys()}))):
                refuse_overwriting_unnamed(argv(spelled)[0], here)
            name, *args = [*itertools.dropwhile(ASSIGNMENT.match, words)] or [""]
            for script in (*scripts_within(words, here), *nested(part), *printf_scripts(pipeline, at), *(
                    piped((), pipeline, at) if reads_script(invoked(words)) else ()), *filter(None, [env_split(words)])):
                judge_overwrites(script, here, known, calling)
            for body in CALL_TEXT["bodies"].get(name, ()) if calling.count(name) < 2 else ():
                judge_overwrites(substituted(body, args), here, known, (*calling, name))
# @req- urk42q


# @req+ REQ-54260750@MTrWbA9_HZWY cqee6w
REPEATS = ("echo", "find", "ls", "printf", "realpath")
READS_LINES = ("mapfile", "read", "readarray")
SHOWS_NAMES = (*NAME_ONLY, *SETTERS, *READS_LINES, "[", "[[", "unset")
KEEPS_PATHS = ("", "cat", "egrep", "grep", "head", "rg", "shuf", "sort", "tac", "tail", "tee", "uniq")
CARRIED = re.compile(r"\$(?:(\w+)|\{(\w+)(?:\[[^]]*\])?(?!##\*/)[^}]*\})|\$\(|`")
WHOLE_LINES = re.compile(r"-n|[\d,;$pqd]+|\\[n0]| |NR *[=<>]+ *\d+")
BRANCHES = re.compile(r"(?<!\S)(?:if|case)(?!\S)")
QUOTES = re.compile(r"""\"(?:\\.|[^"\\])*\"|'[^']*'|\\[$`]""", re.DOTALL)
LOOP_OVER = re.compile(r"(?:for|select)\s+(\w+)\s+in\s*\Z")
XARGS_VALUED = ("-a", "-d", "-E", "-I", "-L", "-n", "-P", "-s", "--arg-file", "--delimiter", "--max-args",
                "--max-chars", "--max-procs")


def expanding(text):
    return QUOTES.sub(lambda found: re.sub(r"\\[$`]" if found[0][0] == '"' else r"[$`]", "", found[0]), text)


def ungrouped(text):
    text = f" {text}"
    while found := re.search(r"(?:\A\s*|[<>])\(", text):
        text = f"{text[:found.end() - 2]} x{text[end_of(text, found.end() - 2):]}"
    return text


def run_by_xargs(words):
    behind = [*itertools.dropwhile(lambda word: os.path.basename(word) != "xargs", words)][1:]
    ran = spread(behind, XARGS_VALUED)[1][:1]
    return behind[behind.index(ran[0]):] if ran else []


def placed(path, here):
    return os.path.join(here, os.path.expanduser(os.path.expandvars(WORKING_FOLDER.sub(lambda _: here, path))))


def files_named(words, here):
    return {os.path.realpath(placed(re.sub(r"^(?:--[\w-]+=|-a)(?=.)", "", word), here)) for word in words if word}


def carries(word, here, held):
    at = 0
    while found := CARRIED.search(word, at):
        name, lead = found[1] or found[2], re.split(r"[\s'\"(=,:]", word[:found.start()])[-1]
        at = found.end() if name else end_of(word, found.start())
        if (not lead or os.path.isdir(os.path.join(placed(lead, here), CORPUS_ROOT_NAME))) and (name in held if name else any(
                prints_paths(script, here, held) for script in groups(word[found.start():at]))):
            return True
    return False


def opens_paths(part, here, held, words=()):
    said = heading(part)
    return bool(held and held & files_named((*words, *stdin_files(said)), here)) or "< <(" in said and any(
        prints_paths(script, here, held) for script in groups(said[said.index("< <("):])) or carries(
            expanding(said.partition("<<<")[2].lstrip()), here, held)


def prints_paths(script, here, held):
    return any(passes_paths(pipeline, here, held)[-1] for pipeline in scan(AMP_REDIRECT.sub(" ", script)))


def passes_paths(pipeline, here, held):
    passing, fed = [], False
    for part in pipeline:
        tool, *args = called_in(part) or [""]
        if tool in ("du", "tree") or tool == "stat" and "%n" in "".join(args) or tool == "git" and (
                "ls-files" in args or any(word.startswith("--name-") for word in args)):
            fed = names_corpus(part, here, False)
        elif tool in REPEATS:
            fed = any(carries(word, here, held) for word in args) or names_corpus(part, here, False) and (
                tool != "ls" or lettered(args, "d") or any(map(GLOB_CHAR.search, args)))
        elif tool in KEEPS_PATHS and not (tool.endswith(("grep", "rg")) and lettered(args, "o")):
            fed = fed or opens_paths(part, here, held, args)
        else:
            fed = (fed or opens_paths(part, here, held, args)) and (tool in ("awk", "sed", "tr") and all(
                WHOLE_LINES.fullmatch(word) or held & files_named([word], here) for word in args) or tool in (
                    "awk", "cut") and bool({"du", "--name-status"} & {*called_in(pipeline[0])}) and not re.search(
                        r"-f ?1\b|\$1\b", " ".join(args)))
        passing.append(fed)
    return passing


@functools.cache
def judge_listings(text, cwd, held=frozenset(), calling=()):
    joins, held, branches = [], {*held}, 0
    pipelines = scan(AMP_REDIRECT.sub(" ", flatten(unescaped(text))), joins)
    for at, (pipeline, before, heres) in enumerate(zip(pipelines, [";", *joins], cwds(pipelines, joins, cwd))):
        branches += len(BRANCHES.findall(COMPOUND.match(masked(pipeline[0]))[0])) - (
            called_in(pipeline[0])[:1] in (["fi"], ["esac"]))
        for here in heres:
            left()
            passing = passes_paths(pipeline, here, held)
            for nth, (part, fed) in enumerate(zip(pipeline, [False, *passing])):
                said = heading(part)
                opened = COMPOUND.match(masked(said)).end()
                words, bare = argv(said)[0], ungrouped(said[opened:])
                spoken, live = argv(bare)[0], argv(expanding(bare))[0]
                called = invoked(live)
                if len(live) > len(called) and carries("".join(called[:1]), here, held):
                    called = live[-len(called) - 1:]
                tool, *args = called or [""]
                if any(carries(word, here, held) for word in stdin_files(said)):
                    deny(DIRECT_READ.format(target=said.strip()))
                run = run_by_xargs(words)
                for reads, shows, ran in (
                        (any(carries(word, here, held) for word in search_operands(called)[1:]),
                         (*SHOWS_NAMES, *CALL_TEXT["bodies"], *["find"][bool({*FIND_RUNS} & {*args}):]), called),
                        (run and (fed or opens_paths(part, here, held, words)), SHOWS_NAMES, run)):
                    if reads and os.path.basename(ran[0]) not in shows and not GIT_READ.search(shlex.join(ran)):
                        deny(DIRECT_READ.format(target=said.strip()))
                if tool in READS_LINES and (fed or any(
                        opens_paths(later, here, held) for after in pipelines[at:] for later in after)):
                    held.update([word for word in args if word and not word.startswith("-")] or ["REPLY", "MAPFILE"])
                header = LOOP_OVER.search(said[:opened])
                expanded = assignments([[expanding(part[opened:])]])
                given = [(header[1], tokens_of(said[opened:]))] if header else expanded.items()
                quoted = set().union(*assignments([[part[opened:]]]).values()).difference(*expanded.values())
                if tool not in ("", *SHOWS_NAMES) and not GIT_READ.search(shlex.join(called)):
                    quoted |= {*search_operands(spoken)}.difference(search_operands(live))
                for name, values in given:
                    if any(carries(word, here, held) for word in values):
                        held.add(name)
                    elif header or not branches and before not in ("&&", "||"):
                        held.discard(name)
                for script in (*scripts_within(words, here), *nested(part), *quoted, *filter(None, [env_split(words)]), *((
                        *piped((), pipeline, nth), *(printf_text(sent[1:]) for sent in map(called_in, pipeline[:nth])
                                                     if sent[:1] == ["printf"])) if reads_script(called) else ())):
                    judge_listings(script, here, frozenset(held), calling)
                for body in CALL_TEXT["bodies"].get(tool, ()) if calling.count(tool) < 2 else ():
                    judge_listings(substituted(body, args), here, frozenset(held), (*calling, tool))
            if passing[-1]:
                held |= files_named((heading(pipeline[-1])[found.start(1):found.end(1)].strip("'\"") for found in
                                     REDIRECT_TARGET.finditer(masked(heading(pipeline[-1])))), here)
# @req- cqee6w


def elucidate_agent(agent_type):
    if not isinstance(agent_type, str):
        return None
    scope, _, name = agent_type.rpartition(":")
    name = name.replace("-", "_")
    return name if scope == "reqctl" and name in ELUCIDATE_AGENTS else None


def stated_paths(roots, agent, field, deadline):
    stated = set()
    for root in roots:
        for manifest in Path(root).glob(".elucidate/*/workflow/*.json"):
            if time.monotonic() > deadline:
                deny(BOUNDARY_LATE)
            try:
                prompts = json.loads(manifest.read_text()).get("prompts") if manifest.is_file() else None
            except (OSError, ValueError, AttributeError):
                prompts = None
            for one in prompts if isinstance(prompts, list) else []:
                if (isinstance(one, dict) and one.get("agent") == agent
                        and isinstance(one.get(field), str) and one[field]):
                    stated.add(os.path.realpath(os.path.join(root, one[field])))
    return stated


# @req> REQ-73144852@yU84_78bOmur mn7d2v
# @req> REQ-85731550@GpdDXMWGeLgC lknm6q
# @req> REQ-92276384@go4CPFwHsTvh 5a7i45
def confine_agent(entry, agent, tool, args, cwd):
    deadline = time.monotonic() + BOUNDARY_CHECK_SECONDS
    if tool in AGENT_WRITES:
        field, role, remedy = "out", "return", WRITE_REMEDY
    elif tool in AGENT_READS and entry in ("judge", "recall"):
        field, role, remedy = "path", "prompt", "Read the one file your prompt names, and nothing else."
    elif tool in (*AGENT_READS, "WebSearch", "WebFetch"):
        return
    else:
        deny(AGENT_TOOL.format(tool=tool, agent=agent))
    targets = [args[key] for key in ("file_path", "notebook_path", "path")
               if isinstance(args.get(key), str) and args[key]]
    if not targets:
        deny(UNNAMED_AGENT_PATH.format(tool=tool, agent=agent))
    roots = {os.path.realpath(root) for root in (cwd, os.environ.get("CLAUDE_PROJECT_DIR") or cwd)}
    stated = stated_paths(roots, agent, field, deadline)
    for target in targets:
        if os.path.realpath(os.path.join(cwd, target)) not in stated:
            deny(OUTSIDE_MANIFESTS.format(tool=tool, target=target, agent=agent,
                                          role=role, remedy=remedy))
    if time.monotonic() > deadline:
        deny(BOUNDARY_LATE)


def decide(data: dict) -> "str | None":
    tool = str(data.get("tool_name") or "")
    # @req> REQ-22704490@u7IClIQOfStA hocc3e
    CALL["bash"] = tool == "Bash"
    args = data.get("tool_input")
    # @req+ REQ-18701923@7CvKXOjSI6Kb hyuozw
    if not isinstance(args, dict):
        deny(UNREADABLE.format(what="the tool input, which is not an object"))
        return None
    for key in ("file_path", "notebook_path", "command"):
        if args.get(key) is not None and not isinstance(args[key], str):
            deny(UNREADABLE.format(what=f"the {key} field"))
    # @req- hyuozw
    cwd = data.get("cwd")
    if not isinstance(cwd, str) or not cwd:
        cwd = os.environ.get("CLAUDE_PROJECT_DIR") or "."
    cwd = os.path.abspath(cwd)

    # @req> REQ-73144852@yU84_78bOmur rlbt24
    # @req> REQ-85731550@GpdDXMWGeLgC ca7ecu
    if entry := elucidate_agent(data.get("agent_type")):
        confine_agent(entry, data["agent_type"], tool, args, cwd)

    # @req> REQ-54260750@MTrWbA9_HZWY haai6c
    if tool not in READS_NO_URL:
        for path in file_urls(args):
            named = flatten(path)
            if CORPUS_DIR.search(named) or is_corpus_root(named) or reaches_corpus(named, cwd):
                deny(DIRECT_READ.format(target=path))

    # @req> REQ-22704490@u7IClIQOfStA qfasw3
    if tool not in ("Bash", "Read", "Grep", "Glob"):
        fields = {spelled for found in named_paths(args) for spelled in (found, unquote(found))}
        for value in dict.fromkeys(spelled for found in named_paths(args) + bare_paths(args)
                                   for spelled in (found, unquote(found))):
            slashed = value.replace("\\", "/")
            named = flatten(slashed)
            if ITEM.search(named):
                deny(f"Direct write of a requirement item blocked: {value}\n{USE_REQCTL}")
            if BASELINE.search(named):
                deny(
                    f"Baselines are generated, never written directly: {value}\n"
                    "Use `reqctl baseline --generate`; approval is the owner's, "
                    "on a pull request."
                )
            if CORPUS_DIR.search(named) or reaches_corpus(slashed, cwd) or value in fields and (
                    is_corpus_root(named) or reaches_corpus(slashed, cwd, True)):
                deny(f"Direct write into the requirements corpus blocked: {value}\n"
                     f"{USE_REQCTL}")

    # @req> REQ-59919160@eEBU6tuB77Dq sdfaun
    if tool not in ("Bash", "Read", "Grep", "Glob"):
        for value in named_paths(args) + bare_paths(args):
            if names_plugin(value) or reaches_plugin(value, cwd):
                deny(PLUGIN_WRITE.format(target=f"{tool} of {value}"))

    # @req> REQ-75564975@kR-BIGM3krAM cxtbyd
    if tool not in ("Bash", "Read", "Grep", "Glob"):
        for value in named_paths(args) + bare_paths(args):
            path = flatten(value.replace("\\", "/"))
            if ORIGIN_HEAD_FILE.search(path):
                deny(MOVES_ORIGIN_HEAD.format(what=f"{tool} of {value}"))
            # @req> REQ-30003727@hxeWJAbWlac7 m6wld7
            if ORIGIN_REF_FILE.search(path):
                deny(MOVES_ORIGIN_REF.format(what=f"{tool} of {value}"))

    # @req> REQ-68392771@WJbbGhVR9pq9 vcozfz
    if tool == "Grep":
        named_paths(args.get("pattern", ""), GLOB_KEY, "pattern")

    # @req> REQ-54260750@MTrWbA9_HZWY xkcay3
    if tool in ("Read", "Grep", "Glob"):
        paths = named_paths(args)
        values = paths + named_paths(args, GLOB_KEY if tool == "Glob" else GREP_GLOB_KEY)
        for value in values:
            named = flatten(value.replace("\\", "/"))
            if (CORPUS_DIR.search(named) or is_corpus_root(named)
                    or value in paths and reaches_corpus(value.replace("\\", "/"), cwd)):
                deny(DIRECT_READ.format(target=value))
        if tool == "Grep" and (root := searched_corpus(args, cwd)):
            deny(SEARCHES_CORPUS.format(base=args.get("path") or cwd, root=root))

    # @req> REQ-30013664@ijHTWP75cTcK dwz6id
    if CONNECTOR_WRITE.search(tool):
        owner, repo, branch = args.get("owner"), args.get("repo"), args.get("branch") or ""
        guard_default(tool, (cwd, [], {}), [
            branch.removeprefix("refs/heads/") if isinstance(branch, str) else None],
            f"{owner}/{repo}" if all(isinstance(v, str) and v for v in (owner, repo)) else None)

    # @req> REQ-62315271@1tyDGuqT4pyh kqkzmn
    if tool.startswith("mcp__") and tool.endswith("create_pull_request"):
        refuse_unpassed_opening(tool, cwd)
    # @req> REQ-87108792@K7z-CFNGy8V_ 3encbc
    if tool not in ("Bash", "Read", "Grep", "Glob"):
        for value in named_paths(args) + bare_paths(args):
            if names_pass_record(value, cwd):
                deny(PASS_WRITE.format(target=f"{tool} of {value}"))

    judge_citation_edit(tool, args, cwd)
    shown = governing(tool, args, cwd)
    commands = [messageless(value) for value in named_paths(args, COMMAND_KEY)]
    # @req> REQ-75038049@zv2WExRPUXOy hwgp36
    CALL["changes_environment"] = any(ENV_CHANGE.search(spoken(judged)) for judged in commands)
    # @req> REQ-60587913@64oissmU4Xo2 5qdzrp
    # @req> REQ-36282702@AWulwIzGtu9G o2rpyz
    CALL_TEXT["said"] = dict.fromkeys(commands)
    # @req> REQ-74982341@IIwAqzZV1bP3 yhpyyt
    CALL_TEXT["run"] = [(text, cwd) for judged in commands for text in {judged, ansi_c(judged)}]
    # @req> REQ-60587913@64oissmU4Xo2 fgboux
    # @req> REQ-36282702@AWulwIzGtu9G qegb32
    CALL_TEXT["identity"] = {
        tuple(words) for judged in commands
        for pipeline in scan(AMP_REDIRECT.sub(" ", flatten(unescaped(judged))))
        for part in pipeline for words in [argv(heading(part))[0]] if sets_identity(words)}
    for judged in commands:
        judge_shell(judged, cwd)
        judge_citation_shell(judged, cwd)
    # @req> REQ-60587913@64oissmU4Xo2 zccpka
    # @req> REQ-36282702@AWulwIzGtu9G u2r5gj
    if any(CONFIG_NAMED.search(spoken(text)) for text in CALL_TEXT["said"] if text not in commands):
        judge_shell.cache_clear()
        for judged in commands:
            judge_shell(judged, cwd)
    # @req> REQ-39866281@m1VRfTQmU3Dg 76s3bk
    for judged, start in CALL_TEXT["run"]:
        judge_overwrites(judged, start)
        # @req> REQ-54260750@MTrWbA9_HZWY j3ndzi
        judge_listings(judged, start)
    return shown


def main() -> None:
    # @req+ REQ-18701923@7CvKXOjSI6Kb mvehq6
    try:
        data = json.load(sys.stdin)
    except Exception:
        deny(UNREADABLE.format(what="the hook input, which is not JSON"))
    if not isinstance(data, dict):
        deny(UNREADABLE.format(what="the hook input, which is not a JSON object"))
    # @req- mvehq6
    # @req+ REQ-51060455@Z5EVUURxm1nV 4gmqti
    try:
        shown = decide(data)
    except Exception as error:
        deny(UNREADABLE.format(what=f"the call: judging it raised {type(error).__name__}"))
    # @req> REQ-97212636@WESMQpogO3Mc v7dqys
    if shown:
        context = json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                                     "additionalContext": shown}}).encode()
        try:
            while context:
                context = context[os.write(1, context):]
        except OSError:
            pass
    sys.exit(0)
    # @req- 4gmqti


# @req> REQ-38288492@4l6tMNjp19tH pygxmx
if __name__ == "__main__":
    # @req> REQ-38288492@4l6tMNjp19tH bhnqhd
    main()
