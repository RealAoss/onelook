"""The ledger file and the operations that read and extend it.

The ledger is one JSON file, ``onelook.json``, meant to be committed. Its
directory is the root that every recorded path is relative to. Records are
only ever appended: sealing a changed set adds a version, and every run
against a set adds a run record.
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Iterable, Sequence

from ._errors import OnelookError
from .hashing import (
    DEFAULT_IGNORE,
    Fingerprint,
    check_newlines,
    clean_pattern,
    combine,
    escape_glob,
    expand,
    fingerprint,
    hash_file,
)

LEDGER_NAME = "onelook.json"
FORMAT = 1
BLIND = "blind"
REPEAT = "repeat"

_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")


def utc_now() -> str:
    """Current time in UTC as ``YYYY-MM-DDTHH:MM:SSZ``."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------
# Ledger


class Ledger:
    """An ``onelook.json`` file held in memory.

    ``path`` may be the file or the directory that contains (or will
    contain) it. Use :meth:`load` to read an existing ledger.
    """

    def __init__(self, path: str | os.PathLike = LEDGER_NAME, data: dict | None = None):
        path = os.fspath(path)
        if os.path.isdir(path):
            path = os.path.join(path, LEDGER_NAME)
        self.path = os.path.abspath(path)
        self.data = data if data is not None else {
            "onelook": FORMAT,
            "engine": None,
            "sets": {},
            "runs": [],
        }

    @classmethod
    def load(cls, path: str | os.PathLike = LEDGER_NAME, create: bool = False) -> "Ledger":
        """Read a ledger. With ``create``, a missing file gives an empty ledger."""
        ledger = cls(path)
        if not os.path.exists(ledger.path):
            if create:
                return ledger
            raise OnelookError(
                f"no ledger at {ledger.path} (it is created by `onelook seal` "
                "or `onelook fingerprint --save`)"
            )
        try:
            with open(ledger.path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError) as exc:
            raise OnelookError(f"cannot read ledger {ledger.path}: {exc}") from exc
        if not isinstance(data, dict) or data.get("onelook") != FORMAT:
            raise OnelookError(
                f"{ledger.path} is not a onelook ledger of format {FORMAT}"
            )
        data.setdefault("engine", None)
        if not isinstance(data.setdefault("sets", {}), dict) or not isinstance(
            data.setdefault("runs", []), list
        ):
            raise OnelookError(f"{ledger.path}: 'sets' must be an object and 'runs' a list")
        ledger.data = data
        return ledger

    def save(self) -> None:
        """Write the ledger as indented UTF-8 JSON with LF line endings.

        The write is atomic: the text goes to a temporary file that is
        flushed to disk and then renamed over the ledger, so an interruption
        leaves either the old ledger or the new one, never half of one.
        """
        text = json.dumps(self.data, indent=2, ensure_ascii=False) + "\n"
        temporary = self.path + ".tmp"
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self.path)

    # -- locations ---------------------------------------------------------

    @property
    def root(self) -> str:
        """The directory holding the ledger; recorded paths are relative to it."""
        return os.path.dirname(self.path)

    @property
    def name(self) -> str:
        return os.path.basename(self.path)

    def full_path(self, relative: str) -> str:
        return os.path.join(self.root, *relative.split("/"))

    def pattern_for(self, path: str | os.PathLike) -> str:
        """Turn a path or glob into a pattern relative to the ledger directory.

        A relative argument is taken relative to the ledger directory. If
        the path exists, glob characters in it are escaped so that it is
        matched literally.
        """
        path = os.fspath(path)
        full = os.path.normpath(path if os.path.isabs(path) else os.path.join(self.root, path))
        relative = self._relative(full, path)
        pattern = "" if relative == "." else relative.replace(os.sep, "/")
        if os.path.lexists(full):
            pattern = escape_glob(pattern)
        return clean_pattern(pattern)

    def _relative(self, full: str, original: str) -> str:
        for target, base in ((full, self.root), (os.path.realpath(full), os.path.realpath(self.root))):
            try:
                relative = os.path.relpath(target, base)
            except ValueError:
                continue
            if relative != ".." and not relative.startswith(".." + os.sep):
                return relative
        raise OnelookError(f"{original} is outside the ledger directory {self.root}")

    # -- engine ------------------------------------------------------------

    @property
    def engine(self) -> dict | None:
        """The engine configuration: ``include``, ``ignore``, ``newlines``."""
        return self.data.get("engine")

    def set_engine(
        self,
        include: Sequence[str],
        ignore: Sequence[str] = DEFAULT_IGNORE,
        newlines: str = "lf",
    ) -> dict:
        """Set which paths constitute the engine. Does not save."""
        include = [self.pattern_for(p) for p in include]
        if not include:
            raise OnelookError("the engine needs at least one path or pattern")
        self.data["engine"] = {
            "include": include,
            "ignore": [clean_pattern(p) for p in ignore],
            "newlines": check_newlines(newlines),
        }
        return self.data["engine"]

    # -- sets and runs -----------------------------------------------------

    @property
    def sets(self) -> dict:
        return self.data["sets"]

    @property
    def runs(self) -> list:
        return self.data["runs"]

    def versions(self, name: str) -> list:
        try:
            return self.sets[name]["versions"]
        except KeyError:
            known = ", ".join(sorted(self.sets)) or "none"
            raise OnelookError(f"no sealed set named {name!r} (sealed sets: {known})") from None

    def version(self, name: str, version: int | None = None) -> dict:
        """One version record of a set; the latest when ``version`` is None."""
        versions = self.versions(name)
        if version is None:
            return versions[-1]
        for record in versions:
            if record.get("version") == version:
                return record
        raise OnelookError(f"set {name!r} has no version {version}")

    def runs_for(self, name: str, version: int | None = None) -> list:
        """Run records for one version of a set, in the order they were made."""
        if version is None:
            version = self.version(name)["version"]
        return [
            r for r in self.runs if r.get("set") == name and r.get("set_version") == version
        ]


# --------------------------------------------------------------------------
# Sealing


def count_items(path: str) -> int | None:
    """Count the items in a file whose format is recognised, else None.

    ``.jsonl`` / ``.ndjson``: non-blank lines. ``.csv`` / ``.tsv``: non-empty
    rows after the header row. ``.json``: length of a top-level array.
    """
    extension = os.path.splitext(path)[1].lower()
    try:
        if extension in (".jsonl", ".ndjson"):
            with open(path, encoding="utf-8-sig") as handle:
                return sum(1 for line in handle if line.strip())
        if extension in (".csv", ".tsv"):
            with open(path, encoding="utf-8-sig", newline="") as handle:
                reader = csv.reader(handle, delimiter="\t" if extension == ".tsv" else ",")
                rows = sum(1 for row in reader if any(cell.strip() for cell in row))
            return max(rows - 1, 0)
        if extension == ".json":
            with open(path, encoding="utf-8-sig") as handle:
                data = json.load(handle)
            return len(data) if isinstance(data, list) else None
    except (OSError, ValueError, csv.Error):
        return None
    return None


@dataclass(frozen=True)
class SealResult:
    """The version record for a set and whether this call created it."""

    record: dict
    created: bool


def seal(
    ledger: Ledger,
    name: str,
    files: Iterable[str | os.PathLike],
    *,
    note: str | None = None,
    new_version: bool = False,
    newlines: str = "lf",
    now: str | None = None,
) -> SealResult:
    """Seal a blind set: record the hash of every file, and save the ledger.

    ``files`` may be files, directories or glob patterns; relative ones are
    taken relative to the ledger directory. Sealing the same content again
    under the same name changes nothing. Sealing different content under an
    existing name raises unless ``new_version`` is set, in which case a new
    version is appended and the earlier ones are kept.
    """
    if not _NAME_RE.match(name or ""):
        raise OnelookError(
            f"invalid set name {name!r}: use letters, digits, '.', '_' and '-'"
        )
    check_newlines(newlines)
    sources: list[str] = []
    for item in files:
        pattern = ledger.pattern_for(item)
        if pattern not in sources:
            sources.append(pattern)
    if not sources:
        raise OnelookError("nothing to seal: give at least one file")
    paths = expand(ledger.root, sources, exclude=(ledger.name,))
    if not paths:
        raise OnelookError("nothing to seal: no file matches " + ", ".join(sources))

    entries = []
    for path in paths:
        full = ledger.full_path(path)
        digest, size = hash_file(full, newlines)
        entries.append(
            {"path": path, "sha256": digest, "size": size, "items": count_items(full)}
        )
    set_hash = combine((e["path"], e["sha256"]) for e in entries)
    counts = [e["items"] for e in entries]
    total = sum(counts) if all(c is not None for c in counts) else None

    existing = ledger.sets.get(name, {}).get("versions", [])
    if existing:
        current = existing[-1]
        if current["set_hash"] == set_hash and current["newlines"] == newlines:
            return SealResult(current, created=False)
        if not new_version:
            raise OnelookError(
                f"set {name!r} is already sealed (version {current['version']}) and "
                f"what you are sealing differs from it ({_difference(current, entries, newlines)}). "
                "A sealed set is not meant to change; if this is deliberate, "
                "use --new-version, which keeps the earlier version and its runs on record."
            )
    record = {
        "version": len(existing) + 1,
        "sealed_at": now or utc_now(),
        "note": note,
        "newlines": newlines,
        "sources": sources,
        "files": entries,
        "items": total,
        "set_hash": set_hash,
    }
    ledger.sets.setdefault(name, {"versions": []})["versions"].append(record)
    ledger.save()
    return SealResult(record, created=True)


def _difference(current: dict, entries: list[dict], newlines: str) -> str:
    if current["newlines"] != newlines:
        return f"newline mode {current['newlines']} -> {newlines}"
    old = {e["path"]: e["sha256"] for e in current["files"]}
    new = {e["path"]: e["sha256"] for e in entries}
    return _describe(
        changed=[p for p in old if p in new and old[p] != new[p]],
        missing=[p for p in old if p not in new],
        added=[p for p in new if p not in old],
    )


def _describe(changed: Sequence[str], missing: Sequence[str], added: Sequence[str]) -> str:
    parts = []
    for label, paths in (("changed", changed), ("missing", missing), ("added", added)):
        if paths:
            parts.append(f"{label}: {', '.join(paths)}")
    return "; ".join(parts) or "no difference"


# --------------------------------------------------------------------------
# Checking a sealed set


@dataclass(frozen=True)
class SetCheck:
    """The result of comparing a sealed version with the files on disk."""

    name: str
    version: int
    intact: bool
    changed: tuple[str, ...]
    missing: tuple[str, ...]
    added: tuple[str, ...]
    set_hash: str

    def describe(self) -> str:
        return "unchanged" if self.intact else _describe(self.changed, self.missing, self.added)


def check_set(ledger: Ledger, name: str, version: int | None = None) -> SetCheck:
    """Re-hash a sealed set and report changed, missing and added files.

    A file is "added" when it matches what was originally sealed (a
    directory or a glob) but is not in the sealed file list.
    """
    record = ledger.version(name, version)
    changed, missing = [], []
    recorded = {e["path"]: e["sha256"] for e in record["files"]}
    for path, digest in recorded.items():
        full = ledger.full_path(path)
        if not os.path.isfile(full):
            missing.append(path)
        elif hash_file(full, record["newlines"])[0] != digest:
            changed.append(path)
    added = [
        p
        for p in expand(ledger.root, record["sources"], exclude=(ledger.name,))
        if p not in recorded
    ]
    return SetCheck(
        name=name,
        version=record["version"],
        intact=not (changed or missing or added),
        changed=tuple(changed),
        missing=tuple(missing),
        added=tuple(added),
        set_hash=record["set_hash"],
    )


# --------------------------------------------------------------------------
# Engine fingerprint


def fingerprint_config(ledger: Ledger, config: dict | None = None) -> Fingerprint:
    """Fingerprint the engine as configured in the ledger (or ``config``)."""
    config = config if config is not None else ledger.engine
    if not config or not config.get("include"):
        raise OnelookError(
            "no engine is configured; say which paths are the engine with "
            "`onelook fingerprint --save PATHS...`"
        )
    return fingerprint(
        ledger.root,
        config["include"],
        config.get("ignore", ()),
        config.get("newlines", "lf"),
        exclude=(ledger.name,),
    )


# --------------------------------------------------------------------------
# Runs


@dataclass(frozen=True)
class RunResult:
    """The appended run record and the command's full output."""

    record: dict
    output: bytes


COMPLETED = "completed"
INTERRUPTED = "interrupted"
_BATCH_EXTENSIONS = (".bat", ".cmd")


def _file_state(path: str) -> tuple[int, int] | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


def is_batch_file(program: str) -> bool:
    """True if Windows would run ``program`` through cmd.exe: a ``.bat`` or
    ``.cmd`` file (Windows ignores trailing dots and spaces in a name)."""
    return program.rstrip(". ").lower().endswith(_BATCH_EXTENSIONS)


def _stop(process: subprocess.Popen) -> None:
    """End a child process that is still running, and reap it."""
    try:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        if process.stdout is not None:
            process.stdout.close()
    except OSError:
        pass


def _engine_comparison(
    ledger: Ledger, previous: list, config: dict | None, engine: Fingerprint
) -> tuple[bool, bool, str | None]:
    """(engine changed since blind, configuration changed since blind,
    fingerprint of this code under the blind run's configuration).

    Fingerprints made with different configurations are not comparable, so
    when the configuration has changed since the blind run, the code being
    measured now is fingerprinted again with the blind run's configuration
    and that is what is compared.
    """
    if not previous:
        return False, False, engine.hash
    blind = previous[0]
    blind_config = blind.get("engine_config")
    current = json.loads(json.dumps(config))
    if blind_config is None or blind_config == current:
        return blind.get("engine_fingerprint") != engine.hash, False, engine.hash
    try:
        comparable = fingerprint_config(ledger, blind_config).hash
    except OnelookError:
        comparable = None
    return blind.get("engine_fingerprint") != comparable, True, comparable


def record_run(
    ledger: Ledger,
    name: str,
    command: Sequence[str],
    *,
    shell: bool = False,
    metrics_file: str | os.PathLike | None = None,
    cwd: str | os.PathLike | None = None,
    tail_lines: int = 20,
    now: str | None = None,
    echo: Callable[[bytes], None] | None = None,
) -> RunResult:
    """Run an evaluation command against a sealed set and record the run.

    Before the command starts, the sealed files are re-hashed (a changed set
    raises and nothing is recorded) and the engine fingerprint is computed.
    The command runs without a shell unless ``shell`` is set; its standard
    output and error are captured together and passed to ``echo`` as they
    arrive. Whatever the exit code, a run record is appended and the ledger
    saved: run 1 of a set version is labelled ``blind``, every later run
    ``repeat``. If the run is interrupted once the command has started (for
    example by Ctrl-C, a ``KeyboardInterrupt``), the command is stopped, the
    run is recorded with status ``interrupted`` (it still takes its number
    and label) and the exception is raised again.

    On Windows, a ``.bat`` or ``.cmd`` program is always run by cmd.exe,
    which interprets ``&``, ``|``, ``>`` and other characters in the
    arguments even without ``shell``; such a program is refused unless
    ``shell`` is set.

    ``metrics_file`` (relative to ``cwd``) is read after the command ends
    and must hold a JSON object.
    """
    command = [os.fspath(c) for c in command]
    if not command:
        raise OnelookError("no command given")
    if not shell and os.name == "nt" and is_batch_file(command[0]):
        raise OnelookError(
            f"refusing to run {command[0]!r} without --shell: on Windows a .bat or "
            ".cmd file is always run by cmd.exe, which interprets characters such "
            "as & | < > ^ % in its arguments, so the arguments would not be passed "
            "as given. Pass --shell only if you accept that the command line is "
            "interpreted by cmd.exe (quote the arguments yourself); nothing recorded"
        )
    sealed = ledger.version(name)
    check = check_set(ledger, name)
    if not check.intact:
        raise OnelookError(
            f"sealed set {name!r} no longer matches its seal ({check.describe()}); "
            "refusing to run, nothing recorded"
        )
    config = ledger.engine
    engine = fingerprint_config(ledger, config)
    previous = ledger.runs_for(name, sealed["version"])
    number = len(previous) + 1
    engine_changed, config_changed, comparable = _engine_comparison(
        ledger, previous, config, engine
    )

    working = os.fspath(cwd) if cwd is not None else os.getcwd()
    metrics_path = None
    before = None
    if metrics_file is not None:
        metrics_path = os.path.join(working, os.fspath(metrics_file))
        before = _file_state(metrics_path)

    # The output is read through a pipe and stored as UTF-8. Without this a
    # Python script on Windows writes to the pipe in the ANSI code page and
    # crashes on the first Arabic or CJK character, using up the blind run.
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")

    started_at = now or utc_now()
    started = time.monotonic()
    try:
        process = subprocess.Popen(
            " ".join(command) if shell else command,
            shell=shell,
            cwd=working,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
    except OSError as exc:
        raise OnelookError(
            f"cannot start {command[0]!r}: {exc.strerror or exc}; nothing recorded"
        ) from exc
    chunks = []
    interruption: BaseException | None = None
    assert process.stdout is not None
    try:
        for chunk in iter(lambda: process.stdout.read1(65536), b""):
            chunks.append(chunk)
            if echo is not None:
                echo(chunk)
        process.stdout.close()
        exit_code = process.wait()
    except BaseException as exc:  # KeyboardInterrupt above all
        interruption = exc
        _stop(process)
        exit_code = process.returncode
    duration = time.monotonic() - started
    output = b"".join(chunks)
    lines = output.decode("utf-8", "replace").splitlines()

    record = {
        "set": name,
        "set_version": sealed["version"],
        "run": number,
        "label": BLIND if number == 1 else REPEAT,
        "status": COMPLETED if interruption is None else INTERRUPTED,
        "time": started_at,
        "set_hash": sealed["set_hash"],
        "engine_fingerprint": engine.hash,
        "engine_files": len(engine.files),
        "engine_config": json.loads(json.dumps(config)),
        "engine_changed_since_blind": engine_changed,
        "engine_config_changed_since_blind": config_changed,
        "command": command,
        "shell": shell,
        "exit_code": exit_code,
        "duration_seconds": round(duration, 3),
        "metrics": None,
        "output_sha256": hashlib.sha256(output).hexdigest(),
        "output_lines": len(lines),
        "output_tail": lines[-tail_lines:] if tail_lines > 0 else [],
    }
    if config_changed:
        # The fingerprint of the measured code under the blind run's
        # configuration; this is what engine_changed_since_blind compares.
        record["engine_fingerprint_with_blind_config"] = comparable
    if interruption is not None:
        record["interrupted_by"] = type(interruption).__name__
        ledger.runs.append(record)
        ledger.save()
        raise interruption
    if metrics_path is not None:
        record["metrics_file"] = os.fspath(metrics_file).replace("\\", "/")
        try:
            with open(metrics_path, encoding="utf-8-sig") as handle:
                metrics = json.load(handle)
            if not isinstance(metrics, dict):
                raise ValueError("the file must contain a JSON object")
            record["metrics"] = metrics
            if before is not None and before == _file_state(metrics_path):
                # Same modification time and size as before the command ran:
                # the command probably did not write it.
                record["metrics_file_unchanged"] = True
        except (OSError, ValueError) as exc:
            record["metrics_error"] = str(exc)
    ledger.runs.append(record)
    ledger.save()
    return RunResult(record=record, output=output)


# --------------------------------------------------------------------------
# Status


@dataclass(frozen=True)
class SetStatus:
    """What currently holds for the latest version of one sealed set."""

    name: str
    version: int
    check: SetCheck
    runs: tuple[dict, ...]
    engine_now: str | None
    engine_error: str | None
    engine_matches: bool | None  # None when there is no run to compare with
    engine_config_differs: bool

    @property
    def blind_run(self) -> dict | None:
        return self.runs[0] if self.runs else None

    @property
    def repeats(self) -> int:
        return max(len(self.runs) - 1, 0)

    @property
    def ok(self) -> bool:
        """True when the set is intact and the engine matches the blind run."""
        return self.check.intact and self.engine_matches is not False


@dataclass(frozen=True)
class Status:
    sets: tuple[SetStatus, ...]

    @property
    def ok(self) -> bool:
        return all(s.ok for s in self.sets)


def set_status(ledger: Ledger, name: str, _cache: dict | None = None) -> SetStatus:
    """Status of one set. The engine is fingerprinted with the configuration
    stored in the blind run's record, so that changing the configuration
    afterwards cannot make changed code look unchanged."""
    cache = _cache if _cache is not None else {}
    sealed = ledger.version(name)
    runs = tuple(ledger.runs_for(name, sealed["version"]))
    engine_now = engine_error = None
    engine_matches = None
    config_differs = False
    if runs:
        config = runs[0].get("engine_config") or ledger.engine
        config_differs = config != ledger.engine
        key = json.dumps(config, sort_keys=True)
        if key not in cache:
            try:
                cache[key] = (fingerprint_config(ledger, config).hash, None)
            except OnelookError as exc:
                cache[key] = (None, str(exc))
        engine_now, engine_error = cache[key]
        engine_matches = engine_now is not None and engine_now == runs[0].get(
            "engine_fingerprint"
        )
    return SetStatus(
        name=name,
        version=sealed["version"],
        check=check_set(ledger, name),
        runs=runs,
        engine_now=engine_now,
        engine_error=engine_error,
        engine_matches=engine_matches,
        engine_config_differs=config_differs,
    )


def status(ledger: Ledger) -> Status:
    """Status of every sealed set, in name order."""
    cache: dict = {}
    return Status(tuple(set_status(ledger, name, cache) for name in sorted(ledger.sets)))


# --------------------------------------------------------------------------
# Internal consistency


def check_ledger(ledger: Ledger) -> list[str]:
    """Look for records that onelook itself would never have written.

    This catches careless hand edits (a renumbered run, a relabelled repeat,
    a file hash that no longer adds up to the set hash). It cannot catch a
    careful one; for that, read the file's history in version control.
    """
    problems: list[str] = []
    sealed: dict[tuple[str, int], str] = {}
    for name, entry in ledger.sets.items():
        versions = entry.get("versions") if isinstance(entry, dict) else None
        if not isinstance(versions, list) or not versions:
            problems.append(f"set {name!r} has no versions")
            continue
        for index, record in enumerate(versions, start=1):
            try:
                if record["version"] != index:
                    problems.append(
                        f"set {name!r}: version {record['version']} is in position {index}"
                    )
                combined = combine((e["path"], e["sha256"]) for e in record["files"])
                if combined != record["set_hash"]:
                    problems.append(
                        f"set {name!r} version {index}: the set hash does not follow "
                        "from the recorded file hashes"
                    )
                check_newlines(record["newlines"])
                record["sources"], record["sealed_at"]
                sealed[(name, index)] = record["set_hash"]
            except (KeyError, TypeError, AttributeError, OnelookError):
                problems.append(f"set {name!r} version {index}: malformed record")
    seen: dict[tuple[str, int], list[dict]] = {}
    for position, run in enumerate(ledger.runs, start=1):
        try:
            key = (run["set"], run["set_version"])
            if key not in sealed:
                problems.append(
                    f"run record {position} refers to set {key[0]!r} version {key[1]}, "
                    "which is not in the ledger"
                )
                continue
            earlier = seen.setdefault(key, [])
            where = f"set {key[0]!r} version {key[1]} run {run['run']}"
            if run["run"] != len(earlier) + 1:
                problems.append(
                    f"{where}: expected run number {len(earlier) + 1} at this position"
                )
            expected = BLIND if not earlier else REPEAT
            if run["label"] != expected:
                problems.append(f"{where}: labelled {run['label']!r}, expected {expected!r}")
            if run["set_hash"] != sealed[key]:
                problems.append(f"{where}: its set hash is not the sealed set hash")
            measured = (
                run.get("engine_fingerprint_with_blind_config")
                if run.get("engine_config_changed_since_blind")
                else run["engine_fingerprint"]
            )
            changed = bool(earlier) and earlier[0]["engine_fingerprint"] != measured
            if run["engine_changed_since_blind"] != changed:
                problems.append(
                    f"{where}: 'engine_changed_since_blind' contradicts the fingerprints"
                )
            if earlier and run["time"] < earlier[-1]["time"]:
                problems.append(f"{where}: dated before the run that precedes it")
            run["exit_code"], run["metrics"]
            earlier.append(run)
        except (KeyError, TypeError):
            problems.append(f"run record {position}: malformed record")
    return problems
