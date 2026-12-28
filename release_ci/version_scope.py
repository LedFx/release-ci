"""Detect release-metadata-only changes for CI planning.

Shared by every LedFx repository that releases through release-please. A
consumer declares its version-bearing files; this module decides whether a
change leaves code, dependencies and build settings alone. A "true" skips the tests, also for a
pull request that anybody can open, so it compares each changed file before and
after, and any doubt is "false":

- only regular files that were modified, with their mode kept;
- the changelog and other release prose: any text;
- the release-please manifest: only its versions;
- a TOML or lock file: only the project's own version, on one line;
- any other declared file: only a bare version, a line that release-please
  marks, or ``__version__``;
- every changed version is the same one, and once one changes, every declared
  file changes with it: half a bump breaks a locked install.

A version is three plain numbers. A pre-release, or a number with a leading
zero, may be one that a build refuses, so it is a doubt too.
"""

from __future__ import annotations

import json
import re
import subprocess
import tomllib
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple, cast

MANIFEST = ".release-please-manifest.json"

#: Release prose: it holds no code, dependency or build setting.
PROSE_METADATA = frozenset({"CHANGELOG.md", "CHANGELOG.rst", MANIFEST})

#: A release version: three numbers without leading zeros, and nothing else.
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
#: What release-please's generic updater replaces on a line, and its markers.
ANY_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[\w.]+)?(?:\+[-\w.]+)?", re.ASCII)
NUMBER = re.compile(r"\b[0-9]+\b", re.ASCII)
INLINE = re.compile(r"x-release-please-(major|minor|patch|version)(?!-)")
BLOCK_START = re.compile(r"x-release-please-start-(major|minor|patch|version)(?!-)")
BLOCK_END = "x-release-please-end"
DUNDER = re.compile(r"""__version__ *= *(["'])([^"']*)\1""")
PARTS = ("major", "minor", "patch")


class Change(NamedTuple):
    """One rewritten version, or one number of it."""

    kind: str  # "version" or one of PARTS
    old: str
    new: str


def _git(root: Path, *arguments: str) -> bytes:
    return subprocess.run(
        ["git", "--no-replace-objects", *arguments],
        cwd=root,
        check=True,
        capture_output=True,
        timeout=30,
    ).stdout


def _merge_base(root: Path, one: str, other: str) -> str:
    """The single merge base, or ValueError when history leaves a doubt."""
    if _git(root, "rev-parse", "--is-shallow-repository").strip() != b"false":
        raise ValueError("shallow history")
    (base,) = _git(root, "merge-base", "--all", one, other).split()
    return base.decode()


def changed_files(root: Path, base: str, head: str) -> list[tuple[str, str, str]]:
    """Path, old blob and new blob of each change.

    ValueError when anything but the content of a regular file changed.
    """
    fields = _git(
        root,
        "diff-tree",
        "-r",
        "--raw",
        "-z",
        "--no-renames",
        "--ignore-submodules=none",
        base,
        head,
        "--",
    ).split(b"\0")[:-1]
    changes: list[tuple[str, str, str]] = []
    for meta, path in zip(fields[::2], fields[1::2], strict=True):
        old_mode, new_mode, old, new, status = meta.decode().lstrip(":").split()
        if (
            status != "M"
            or old_mode != new_mode
            or old_mode not in {"100644", "100755"}
        ):
            raise ValueError("not a plain modification")
        changes.append((path.decode(), old, new))
    return changes


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def manifest_changes(old: str, new: str) -> list[Change] | None:
    """The versions the release-please manifest rewrites, or None for more."""
    before: object = json.loads(old, object_pairs_hook=_object)
    after: object = json.loads(new, object_pairs_hook=_object)
    if not isinstance(before, dict) or not isinstance(after, dict):
        return None
    was = cast(dict[str, object], before)
    now = cast(dict[str, object], after)
    if was.keys() != now.keys():
        return None
    changes: list[Change] = []
    for key, value in was.items():
        replacement = now[key]
        if not isinstance(value, str) or not isinstance(replacement, str):
            return None
        if value != replacement:
            changes.append(Change("version", value, replacement))
    return changes


def _own_table(
    document: dict[str, object], package_name: str
) -> dict[str, object] | None:
    """The one table that declares the project's own version."""
    found: list[dict[str, object]] = []
    for key in ("project", "package"):
        value = document.get(key)
        entries = cast(list[object], value) if isinstance(value, list) else [value]
        found += [
            cast(dict[str, object], entry)
            for entry in entries
            if isinstance(entry, dict)
            and cast(dict[str, object], entry).get("name") == package_name
        ]
    return found[0] if len(found) == 1 else None


def toml_changes(old: str, new: str, package_name: str) -> list[Change] | None:
    """The project's own version, when its one line is all that changed."""
    lines = [
        (a, b) for a, b in zip(old.split("\n"), new.split("\n"), strict=True) if a != b
    ]
    before: dict[str, object] = tomllib.loads(old)
    after: dict[str, object] = tomllib.loads(new)
    was = _own_table(before, package_name)
    now = _own_table(after, package_name)
    if len(lines) != 1 or was is None or now is None:
        return None
    value, replacement = was.get("version"), now.get("version")
    if not isinstance(value, str) or not isinstance(replacement, str):
        return None
    was["version"] = now["version"] = ""
    line, rewritten = lines[0]
    # The last test refuses a comment or anything else changed on that line.
    if before != after or line.replace(value, replacement, 1) != rewritten:
        return None
    return [Change("version", value, replacement)]


def _scopes(lines: list[str]) -> list[str | None]:
    """What release-please would rewrite on each line, as its updater reads."""
    scopes: list[str | None] = []
    block: str | None = None
    for line in lines:
        inline = INLINE.search(line)
        if inline:
            scopes.append(inline[1])
            continue
        scopes.append(block)
        if block:
            if BLOCK_END in line:
                block = None
        elif start := BLOCK_START.search(line):
            block = start[1]
    return scopes


def _replaced(
    old: str, new: str, was: re.Match[str] | None, now: re.Match[str] | None, group: int
) -> tuple[str, str] | None:
    """The two matched texts, when nothing around them differs."""
    if was is None or now is None:
        return None
    if old[: was.start(group)] != new[: now.start(group)]:
        return None
    if old[was.end(group) :] != new[now.end(group) :]:
        return None
    return was[group], now[group]


def line_changes(old: str, new: str) -> list[Change] | None:
    """The versions rewritten in a source or text file, or None for more."""
    before, after = old.split("\n"), new.split("\n")
    bare = before[1:] in ([], [""]) and after[1:] == before[1:]
    if bare and VERSION.fullmatch(before[0]) and VERSION.fullmatch(after[0]):
        return [Change("version", before[0], after[0])]
    changes: list[Change] = []
    for a, b, scope, rescope in zip(
        before, after, _scopes(before), _scopes(after), strict=True
    ):
        if a == b:
            continue
        texts = None
        kind = "version"
        if scope is not None and scope == rescope:
            kind = scope
            pattern = ANY_VERSION if scope == "version" else NUMBER
            texts = _replaced(a, b, pattern.search(a), pattern.search(b), 0)
        if texts is None:
            kind = "version"
            texts = _replaced(a, b, DUNDER.match(a), DUNDER.match(b), 2)
        if texts is None:
            return None
        changes.append(Change(kind, *texts))
    return changes


def one_release(changes: list[Change]) -> bool:
    """True when every change rewrites one and the same version."""
    full = {(c.old, c.new) for c in changes if c.kind == "version"}
    parts = [c for c in changes if c.kind != "version"]
    if not full:
        return not parts
    if len(full) > 1:
        return False
    ((old, new),) = full
    was, now = VERSION.fullmatch(old), VERSION.fullmatch(new)
    if was is None or now is None:
        return False
    return all(
        (c.old, c.new) == (was[PARTS.index(c.kind) + 1], now[PARTS.index(c.kind) + 1])
        for c in parts
    )


def version_only_change(
    root: Path,
    *,
    base: str,
    head: str,
    package_name: str,
    versioned_manifests: Iterable[str],
    prose_metadata: frozenset[str] = PROSE_METADATA,
    simple_version_files: frozenset[str] = frozenset(),
) -> bool:
    """True when the whole diff is release metadata, not code or build settings.

    ``base`` is caller-chosen: origin's main with ``...HEAD`` for a pull request
    (from the merge base), origin's main itself for a merge queue entry, the
    push's before commit for a direct push. Fails open on any git problem and on any
    file it cannot read.
    """
    declared = frozenset(versioned_manifests) | simple_version_files
    try:
        if "..." in base:
            left, _, right = base.partition("...")
            base = _merge_base(root, left, right)
        listed = changed_files(root, base, head)
        changes: list[Change] = []
        found: list[Change] | None
        for path, old_blob, new_blob in listed:
            old = _git(root, "cat-file", "blob", old_blob).decode()
            new = _git(root, "cat-file", "blob", new_blob).decode()
            if path == MANIFEST:
                found = manifest_changes(old, new)
            elif path in declared and path.endswith((".toml", ".lock")):
                found = toml_changes(old, new, package_name)
            elif path in declared:
                found = line_changes(old, new)
            elif path in prose_metadata:
                found = []
            else:
                return False
            if found is None:
                return False
            changes += found
        if changes and not declared <= {path for path, _, _ in listed}:
            return False
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        return False
    return bool(listed) and one_release(changes)
