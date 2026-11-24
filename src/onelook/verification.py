"""``onelook verify``: recompute everything and test the published claim.

Three things are checked, in this order:

1. The ledger is internally consistent (run numbers, labels and hashes are
   what onelook would have written).
2. Each sealed set is re-hashed and the engine is re-fingerprinted.
3. If the README contains onelook report blocks, each block is compared
   with the report regenerated from the ledger and the files present.

The verdict depends on whether there is a published claim to test. With
report blocks in the README, verification succeeds when every block says
exactly what is true now; a block that honestly states "the engine has
changed" verifies, and a block that says it has not when it has is refuted.
Without blocks, verification succeeds when every set is intact and the
engine still matches each blind run (the same test as ``onelook status``).
"""

from __future__ import annotations

import difflib
import os
from dataclasses import dataclass

from ._errors import OnelookError
from .ledger import Ledger, check_ledger, status
from .reporting import extract_blocks, normalise_block, render_block, set_report

OK, FAIL, NOTE = "ok", "FAIL", "note"


@dataclass(frozen=True)
class Verification:
    ok: bool
    lines: tuple[tuple[str, str], ...]
    readme: str | None
    blocks: int


def verify(ledger: Ledger, readme: str | os.PathLike | None = None) -> Verification:
    """Verify the ledger against the files, and a README against both.

    ``readme`` defaults to ``README.md`` beside the ledger when that file
    exists. Naming a README that has no onelook block is a failure; the
    default README having none is not.
    """
    lines: list[tuple[str, str]] = []
    explicit = readme is not None
    if readme is None:
        candidate = os.path.join(ledger.root, "README.md")
        readme = candidate if os.path.isfile(candidate) else None
    else:
        readme = os.fspath(readme)

    problems = check_ledger(ledger)
    if problems:
        lines.extend((FAIL, f"ledger: {p}") for p in problems)
        lines.append((NOTE, "the ledger is inconsistent, so nothing else was checked"))
        return Verification(False, tuple(lines), readme, 0)
    lines.append(
        (
            OK,
            f"ledger is internally consistent ({len(ledger.sets)} sealed "
            f"set{'s' if len(ledger.sets) != 1 else ''}, {len(ledger.runs)} run "
            f"record{'s' if len(ledger.runs) != 1 else ''})",
        )
    )

    blocks: list[tuple[str, str]] = []
    if readme is not None:
        try:
            with open(readme, encoding="utf-8") as handle:
                blocks = extract_blocks(handle.read())
        except (OSError, UnicodeDecodeError) as exc:
            raise OnelookError(f"cannot read {readme}: {exc}") from exc

    ok = True
    current = status(ledger)
    bad = NOTE if blocks else FAIL  # with a published claim, the claim is the test
    for item in current.sets:
        label = f"set {item.name!r} (version {item.version})"
        if item.check.intact:
            lines.append((OK, f"{label}: sealed files match their recorded hashes"))
        else:
            lines.append((bad, f"{label}: sealed files differ ({item.check.describe()})"))
        if item.engine_matches is None:
            lines.append((NOTE, f"{label}: no run recorded"))
        elif item.engine_matches:
            lines.append((OK, f"{label}: engine matches the blind run's fingerprint"))
        elif item.engine_error:
            lines.append((bad, f"{label}: engine cannot be fingerprinted ({item.engine_error})"))
        else:
            lines.append((bad, f"{label}: engine differs from the blind run's fingerprint"))
        if item.repeats:
            lines.append(
                (NOTE, f"{label}: {item.repeats} repeat run{'s' if item.repeats != 1 else ''} on record")
            )
        if not blocks and not item.ok:
            ok = False

    if blocks:
        shown = os.path.basename(readme)
        for name, body in blocks:
            if name not in ledger.sets:
                lines.append((FAIL, f"{shown}: has a block for {name!r}, which is not in the ledger"))
                ok = False
                continue
            expected = render_block(set_report(ledger, name))
            if normalise_block(body) == normalise_block(expected):
                lines.append(
                    (OK, f"{shown}: the report for {name!r} matches the ledger and the files here")
                )
            else:
                ok = False
                lines.append(
                    (FAIL, f"{shown}: the report for {name!r} does not match; differences "
                           "(- README, + recomputed):")
                )
                diff = difflib.unified_diff(
                    normalise_block(body).split("\n"),
                    normalise_block(expected).split("\n"),
                    lineterm="",
                    n=0,
                )
                lines.extend(
                    (FAIL, "  " + line)
                    for line in diff
                    if not line.startswith(("---", "+++", "@@"))
                )
    elif readme is not None and explicit:
        lines.append((FAIL, f"{os.path.basename(readme)}: no onelook report block found"))
        ok = False
    elif readme is not None:
        lines.append(
            (NOTE, f"{os.path.basename(readme)}: no onelook report block; checked the ledger and files only")
        )
    else:
        lines.append((NOTE, "no README checked; checked the ledger and files only"))
    return Verification(ok, tuple(lines), readme, len(blocks))
