"""Content hashes, path patterns and the combined fingerprint.

Everything onelook claims rests on three definitions, all in this file.

File hash
    SHA-256 of the file's bytes. In the default newline mode ``"lf"`` every
    CRLF pair (bytes 0D 0A) is replaced by a single LF (0A) before hashing;
    a CR that is not followed by LF is left alone. In mode ``"exact"`` the
    bytes are hashed as they are. The recorded size is the number of bytes
    that were hashed.

Paths
    Relative to the directory that holds the ledger, with ``/`` as the
    separator on every operating system, case preserved as stored on disk.

Combined hash (set hash and engine fingerprint)
    SHA-256 of the ASCII line ``onelook-fingerprint-v1`` followed by LF,
    then, for each file in ascending order of its path (compared by Unicode
    code point), the path in UTF-8, one NUL byte, the 64 lowercase hex
    characters of the file hash, and LF.

Patterns
    ``*`` matches within one path segment, ``?`` one character, ``[abc]`` a
    character class (``[!abc]`` negated), and a segment that is exactly
    ``**`` matches any number of segments including none. A pattern matches
    a file if it matches the file's path or any directory above it, so
    ``src`` selects everything under ``src``. Include patterns are anchored
    at the ledger directory. An ignore pattern without ``/`` is compared
    with every segment of the path, so ``__pycache__`` and ``*.pyc`` apply
    at any depth. Backslashes in patterns are read as ``/``. Matching is
    case-sensitive on every operating system. Directory symlinks are not
    followed; file symlinks are read through.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from typing import Iterable, Sequence

from ._errors import OnelookError

NEWLINE_MODES = ("lf", "exact")
FINGERPRINT_HEADER = b"onelook-fingerprint-v1\n"
DEFAULT_IGNORE = (".git", "__pycache__", "*.pyc")

_CHUNK = 1 << 16


def check_newlines(newlines: str) -> str:
    if newlines not in NEWLINE_MODES:
        raise OnelookError(
            f"unknown newline mode {newlines!r}; use one of {', '.join(NEWLINE_MODES)}"
        )
    return newlines


def hash_bytes(data: bytes, newlines: str = "lf") -> tuple[str, int]:
    """Return ``(sha256 hex, number of bytes hashed)`` for in-memory data."""
    check_newlines(newlines)
    if newlines == "lf":
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest(), len(data)


def hash_file(path: str | os.PathLike, newlines: str = "lf") -> tuple[str, int]:
    """Return ``(sha256 hex, number of bytes hashed)`` for a file."""
    check_newlines(newlines)
    digest = hashlib.sha256()
    size = 0
    carry = b""
    try:
        with open(path, "rb") as handle:
            while True:
                chunk = handle.read(_CHUNK)
                if not chunk:
                    break
                if newlines == "lf":
                    # A CR at the end of a chunk may be the first half of a
                    # CRLF pair, so it is held back until the next chunk.
                    chunk = carry + chunk
                    carry = b""
                    if chunk.endswith(b"\r"):
                        chunk, carry = chunk[:-1], b"\r"
                    chunk = chunk.replace(b"\r\n", b"\n")
                digest.update(chunk)
                size += len(chunk)
    except OSError as exc:
        raise OnelookError(f"cannot read {os.fspath(path)}: {exc.strerror or exc}") from exc
    if carry:
        digest.update(carry)
        size += len(carry)
    return digest.hexdigest(), size


def combine(entries: Iterable[tuple[str, str]]) -> str:
    """Combine ``(path, file hash)`` pairs into one hash; see the module text."""
    digest = hashlib.sha256(FINGERPRINT_HEADER)
    for path, file_hash in sorted(entries):
        digest.update(path.encode("utf-8", "surrogateescape"))
        digest.update(b"\0")
        digest.update(file_hash.encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


# --------------------------------------------------------------------------
# Patterns


def clean_pattern(text: str) -> str:
    """Normalise a pattern: ``/`` separators, no ``.`` or empty segments."""
    segments = [s for s in text.replace("\\", "/").split("/") if s not in ("", ".")]
    if ".." in segments:
        raise OnelookError(f"pattern {text!r} must not contain '..'")
    return "/".join(segments)


def escape_glob(path: str) -> str:
    """Escape ``*``, ``?`` and ``[`` so a literal path can be used as a pattern."""
    return re.sub(r"([*?\[])", r"[\1]", path)


def _segment_regex(segment: str) -> str:
    out = []
    i = 0
    while i < len(segment):
        char = segment[i]
        if char == "*":
            out.append("[^/]*")
        elif char == "?":
            out.append("[^/]")
        elif char == "[":
            end = segment.find("]", i + 2)
            if end == -1:
                out.append(re.escape(char))
            else:
                body = segment[i + 1 : end]
                negate = body.startswith("!")
                if negate:
                    body = body[1:]
                inner = "".join(c if c == "-" else re.escape(c) for c in body)
                out.append("[" + ("^/" if negate else "") + inner + "]")
                i = end
        else:
            out.append(re.escape(char))
        i += 1
    return "".join(out)


class Pattern:
    """One compiled include or ignore pattern."""

    def __init__(self, text: str, floating: bool = False):
        self.text = clean_pattern(text)
        self.segments = self.text.split("/") if self.text else []
        self.floating = (
            floating and len(self.segments) == 1 and self.segments[0] != "**"
        )
        self._segment_res = [
            None if s == "**" else re.compile(_segment_regex(s) + r"\Z", re.S)
            for s in self.segments
        ]
        body = []
        last = len(self.segments) - 1
        for index, segment in enumerate(self.segments):
            if segment == "**":
                body.append(".*" if index == last else "(?:[^/]+/)*")
            else:
                body.append(_segment_regex(segment) + ("" if index == last else "/"))
        if not self.segments:
            regex = ".*"
        else:
            prefix = "(?:.*/)?" if self.floating else ""
            regex = prefix + "".join(body) + "(?:/.*)?"
        self._regex = re.compile(regex + r"\Z", re.S)

    def matches(self, path: str) -> bool:
        """True if the pattern selects this ``/``-separated relative path."""
        return self._regex.match(path) is not None

    def may_match_under(self, directory: Sequence[str]) -> bool:
        """True if some path below this directory could match (used to prune)."""
        if self.floating:
            return True
        for index, name in enumerate(directory):
            if index >= len(self.segments):
                return True
            compiled = self._segment_res[index]
            if compiled is None:
                return True
            if compiled.match(name) is None:
                return False
        return True


def expand(
    root: str | os.PathLike,
    include: Sequence[str],
    ignore: Sequence[str] = (),
    exclude: Iterable[str] = (),
) -> list[str]:
    """List the files under ``root`` selected by the patterns.

    Returns ``/``-separated paths relative to ``root``, sorted. ``exclude``
    holds exact relative paths that are never returned (the ledger itself).
    """
    root = os.fspath(root)
    includes = [Pattern(p) for p in include]
    ignores = [Pattern(p, floating=True) for p in ignore]
    excluded = set(exclude)
    found: list[str] = []

    def walk(directory: str, segments: list[str]) -> None:
        try:
            names = sorted(os.listdir(directory))
        except OSError as exc:
            raise OnelookError(f"cannot list {directory}: {exc.strerror or exc}") from exc
        for name in names:
            here = segments + [name]
            relative = "/".join(here)
            if any(p.matches(relative) for p in ignores):
                continue
            full = os.path.join(directory, name)
            if os.path.isdir(full):
                if os.path.islink(full):
                    continue
                if any(p.may_match_under(here) for p in includes):
                    walk(full, here)
            elif os.path.isfile(full):
                if relative not in excluded and any(p.matches(relative) for p in includes):
                    found.append(relative)

    if includes:
        walk(root, [])
    return sorted(found)


# --------------------------------------------------------------------------
# Fingerprint


@dataclass(frozen=True)
class Fingerprint:
    """The combined hash of a set of files, with the per-file hashes."""

    hash: str
    files: tuple[tuple[str, str], ...]
    newlines: str

    def __str__(self) -> str:
        return self.hash


def fingerprint(
    root: str | os.PathLike,
    include: Sequence[str],
    ignore: Sequence[str] = DEFAULT_IGNORE,
    newlines: str = "lf",
    exclude: Iterable[str] = (),
) -> Fingerprint:
    """Fingerprint the files under ``root`` selected by the patterns.

    Raises :class:`OnelookError` when no file is selected, because a
    fingerprint of nothing would compare equal to any other empty selection.
    """
    check_newlines(newlines)
    root = os.fspath(root)
    paths = expand(root, include, ignore, exclude)
    if not paths:
        raise OnelookError(
            "no files match the engine patterns: " + ", ".join(include or ["(none)"])
        )
    files = tuple(
        (path, hash_file(os.path.join(root, *path.split("/")), newlines)[0])
        for path in paths
    )
    return Fingerprint(hash=combine(files), files=files, newlines=newlines)
