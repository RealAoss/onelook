"""The README report: a paragraph and a table per sealed set.

The report is a pure function of the ledger and the files on disk. It
contains no generation time, so ``onelook verify`` can regenerate it and
compare it with the copy in a README.
"""

from __future__ import annotations

import re

from ._errors import OnelookError
from .ledger import Ledger, SetStatus, set_status

CAVEAT = (
    "onelook records which files and which code each run measured; it cannot "
    "show that the set was unseen while the code was written."
)

_BLOCK_RE = re.compile(
    r"<!-- onelook:begin (?P<name>[A-Za-z0-9._-]+) -->.*?<!-- onelook:end (?P=name) -->",
    re.S,
)


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" + ("" if count == 1 else "s")


def _times(count: int) -> str:
    return {0: "never", 1: "once", 2: "twice"}.get(count, f"{count} times")


def _short(digest: str | None) -> str:
    return (digest or "")[:12]


def _date(timestamp: str | None) -> str:
    return (timestamp or "")[:10]


def _ranges(numbers: list[int]) -> str:
    """[2, 3, 4, 6] -> '2-4, 6'."""
    parts = []
    start = previous = None
    for number in numbers + [None]:
        if start is None:
            start = previous = number
        elif number is not None and number == previous + 1:
            previous = number
        else:
            parts.append(str(start) if start == previous else f"{start}-{previous}")
            start = previous = number
    return ", ".join(parts)


def flatten(metrics: dict | None, prefix: str = "") -> dict:
    """Flatten a metrics object to scalar values with dotted keys.

    Lists are left out; nested objects are flattened.
    """
    out: dict = {}
    for key, value in (metrics or {}).items():
        name = prefix + str(key)
        if isinstance(value, dict):
            out.update(flatten(value, name + "."))
        elif value is None or isinstance(value, (bool, int, float, str)):
            out[name] = value
    return out


def format_value(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return format(value, ".4g")
    return str(value)


def _metrics_phrase(run: dict) -> str | None:
    flat = flatten(run.get("metrics"))
    if not flat:
        return None
    return ", ".join(f"{key} {format_value(value)}" for key, value in flat.items())


def _run_summary(run: dict) -> dict:
    return {
        "run": run["run"],
        "label": run["label"],
        "status": run.get("status", "completed"),
        "time": run["time"],
        "exit_code": run["exit_code"],
        "engine_fingerprint": run["engine_fingerprint"],
        "engine_changed_since_blind": run["engine_changed_since_blind"],
        "metrics": run.get("metrics"),
    }


def _config_changed(run: dict, blind: dict) -> bool:
    """Did this run use a different engine configuration from the blind run?"""
    if "engine_config_changed_since_blind" in run:
        return bool(run["engine_config_changed_since_blind"])
    return run.get("engine_config") != blind.get("engine_config")


def _engine_changed(run: dict, blind: dict) -> bool:
    """Did this run measure different engine code from the blind run?

    Fingerprints taken with different configurations are not comparable, so
    a run whose configuration differs is judged by its fingerprint under the
    blind run's configuration, as recorded when it ran.
    """
    if run.get("engine_config_changed_since_blind"):
        measured = run.get("engine_fingerprint_with_blind_config")
    else:
        measured = run["engine_fingerprint"]
    return measured != blind["engine_fingerprint"]


def set_report(ledger: Ledger, name: str, status: SetStatus | None = None) -> dict:
    """Facts about one sealed set, plus the paragraph (``text``) and table."""
    status = status or set_status(ledger, name)
    sealed = ledger.version(name)
    runs = list(status.runs)
    blind = runs[0] if runs else None
    facts = {
        "set": name,
        "version": sealed["version"],
        "sealed_at": sealed["sealed_at"],
        "note": sealed.get("note"),
        "newlines": sealed["newlines"],
        "files": len(sealed["files"]),
        "items": sealed.get("items"),
        "set_hash": sealed["set_hash"],
        "intact": status.check.intact,
        "changed": list(status.check.changed),
        "missing": list(status.check.missing),
        "added": list(status.check.added),
        "run_count": len(runs),
        "blind_run": _run_summary(blind) if blind else None,
        "repeat_runs": [_run_summary(r) for r in runs[1:]],
        "engine_fingerprint_at_blind_run": blind["engine_fingerprint"] if blind else None,
        "engine_fingerprint_now": status.engine_now,
        "engine_error": status.engine_error,
        "engine_matches_blind_run": status.engine_matches,
        "runs_with_changed_engine": [r["run"] for r in runs[1:] if _engine_changed(r, blind)],
        "runs_with_changed_engine_config": [
            r["run"] for r in runs[1:] if _config_changed(r, blind)
        ],
        "earlier_versions": [
            {
                "version": v["version"],
                "sealed_at": v["sealed_at"],
                "run_count": len(ledger.runs_for(name, v["version"])),
            }
            for v in ledger.versions(name)[:-1]
        ],
        "holds": status.ok,
    }
    facts["text"] = _paragraph(facts, runs)
    facts["table"] = _table(runs)
    return facts


def _paragraph(facts: dict, runs: list[dict]) -> str:
    parts = []
    head = f"Sealed set `{facts['set']}`"
    if facts["version"] > 1:
        head += f" (version {facts['version']})"
    size = _plural(facts["files"], "file")
    if facts["items"] is not None:
        size += f", {_plural(facts['items'], 'item')}"
    head += f": {size}, sealed {_date(facts['sealed_at'])}"
    if facts["note"]:
        head += f" (note: {facts['note']})"
    parts.append(head + ".")
    for earlier in facts["earlier_versions"]:
        parts.append(
            f"Version {earlier['version']} of this set was sealed "
            f"{_date(earlier['sealed_at'])} and run {_times(earlier['run_count'])} "
            "before it was replaced."
        )

    if facts["intact"]:
        parts.append(
            f"The sealed files are unchanged since sealing (set hash `{_short(facts['set_hash'])}`)."
        )
    else:
        detail = "; ".join(
            f"{label}: {', '.join(facts[label])}"
            for label in ("changed", "missing", "added")
            if facts[label]
        )
        parts.append(
            f"The sealed files have changed since sealing ({detail}), so the recorded "
            "numbers do not describe the files in this checkout."
        )

    if not runs:
        parts.append("No run has been recorded against this set, so there is no number to report.")
        parts.append(CAVEAT)
        return " ".join(parts)

    blind = runs[0]
    blind_numbers = _metrics_phrase(blind)
    if len(runs) == 1:
        parts.append(f"It has been run once, on {_date(blind['time'])}; that run is the blind run.")
    else:
        parts.append(
            f"It has been run {_times(len(runs))}; only run 1, on {_date(blind['time'])}, is blind."
        )
    if blind.get("status") == "interrupted":
        parts.append("The blind run was interrupted before the command finished.")
    elif blind["exit_code"] != 0:
        parts.append(f"The blind run exited with code {blind['exit_code']}.")
    if blind_numbers:
        parts.append(f"Blind-run numbers: {blind_numbers}.")
    else:
        parts.append("The blind run recorded no metrics.")
    if len(runs) > 1:
        latest = runs[-1]
        sentence = (
            f"The latest run is run {latest['run']} of the same set, a repeat, "
            "and is not blind"
        )
        latest_numbers = _metrics_phrase(latest)
        sentence += f": {latest_numbers}" if latest_numbers else "; it recorded no metrics"
        sentence += "; the first-run numbers were " + (
            blind_numbers if blind_numbers else "not recorded"
        )
        parts.append(sentence + ".")

    recorded = f"The engine fingerprint at the blind run was `{_short(blind['engine_fingerprint'])}`"
    if facts["engine_matches_blind_run"]:
        parts.append(recorded + "; the engine files in this checkout match it.")
    elif facts["engine_fingerprint_now"] is None:
        parts.append(
            recorded + "; it cannot be recomputed in this checkout, so the numbers "
            "cannot be tied to this code."
        )
    else:
        parts.append(
            recorded + "; the engine files in this checkout have a different fingerprint "
            f"(`{_short(facts['engine_fingerprint_now'])}`), so the blind-run numbers "
            "describe earlier code, not this checkout."
        )
    changed = facts["runs_with_changed_engine"]
    if changed:
        parts.append(
            "The engine was changed after the blind run: "
            f"{'run' if len(changed) == 1 else 'runs'} {_ranges(changed)} measured "
            "different code."
        )
    reconfigured = facts["runs_with_changed_engine_config"]
    if reconfigured:
        same = [r for r in reconfigured if r not in changed]
        sentence = (
            "The engine configuration (which files count as the engine) was edited "
            f"after the blind run: {'run' if len(reconfigured) == 1 else 'runs'} "
            f"{_ranges(reconfigured)} used a different configuration"
        )
        if same:
            sentence += (
                f"; compared with the blind run's configuration, "
                f"{'run' if len(same) == 1 else 'runs'} {_ranges(same)} measured the "
                "same engine files as the blind run"
            )
        parts.append(sentence + ".")
    parts.append(CAVEAT)
    return " ".join(parts)


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _table(runs: list[dict]) -> dict | None:
    if not runs:
        return None
    keys: list[str] = []
    flats = []
    for run in runs:
        flat = flatten(run.get("metrics"))
        flats.append(flat)
        keys.extend(k for k in flat if k not in keys)
    columns = ["run", "label", "date", "exit", "engine"] + keys
    rows = []
    for run, flat in zip(runs, flats):
        rows.append(
            [
                str(run["run"]),
                run["label"],
                _date(run["time"]),
                str(run["exit_code"]),
                f"`{_short(run['engine_fingerprint'])}`",
            ]
            + [format_value(flat[k]) if k in flat else "-" for k in keys]
        )
    return {"columns": columns, "rows": rows}


def render_block(facts: dict) -> str:
    """Markdown for one set, wrapped in the markers ``verify`` looks for."""
    lines = [f"<!-- onelook:begin {facts['set']} -->", facts["text"]]
    table = facts["table"]
    if table:
        lines.append("")
        lines.append("| " + " | ".join(_cell(c) for c in table["columns"]) + " |")
        lines.append("|" + "|".join(" --- " for _ in table["columns"]) + "|")
        for row in table["rows"]:
            lines.append("| " + " | ".join(_cell(c) for c in row) + " |")
        lines.append("")
    lines.append(f"<!-- onelook:end {facts['set']} -->")
    return "\n".join(lines)


def report(ledger: Ledger, names: list[str] | None = None) -> list[dict]:
    """Report facts for the named sets, or for every set in name order."""
    names = list(names) if names else sorted(ledger.sets)
    if not names:
        raise OnelookError("the ledger has no sealed sets to report on")
    return [set_report(ledger, name) for name in names]


def render_markdown(reports: list[dict]) -> str:
    return "\n\n".join(render_block(r) for r in reports) + "\n"


def extract_blocks(text: str) -> list[tuple[str, str]]:
    """Find ``(set name, block text)`` for each onelook block in a document."""
    return [(m.group("name"), m.group(0)) for m in _BLOCK_RE.finditer(text)]


def normalise_block(text: str) -> str:
    """Ignore line-ending style and trailing spaces when comparing blocks."""
    lines = text.replace("\r\n", "\n").split("\n")
    return "\n".join(line.rstrip() for line in lines).strip()


def write_blocks(path: str, reports: list[dict]) -> list[str]:
    """Replace each set's block in a file, appending blocks that are absent.

    Returns one line per set saying what was done. The file's existing
    line-ending style is kept.
    """
    try:
        with open(path, encoding="utf-8", newline="") as handle:
            text = handle.read()
    except FileNotFoundError:
        text = ""
    except OSError as exc:
        raise OnelookError(f"cannot read {path}: {exc}") from exc
    newline = "\r\n" if "\r\n" in text else "\n"
    done = []
    for facts in reports:
        block = render_block(facts).replace("\n", newline)
        pattern = re.compile(
            r"<!-- onelook:begin {0} -->.*?<!-- onelook:end {0} -->".format(
                re.escape(facts["set"])
            ),
            re.S,
        )
        if pattern.search(text):
            text = pattern.sub(lambda _match: block, text, count=1)
            done.append(f"updated the block for {facts['set']!r}")
        else:
            if text and not text.endswith(("\n", "\r")):
                text += newline
            text += (newline if text else "") + block + newline
            done.append(f"appended a block for {facts['set']!r}")
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)
    return done
