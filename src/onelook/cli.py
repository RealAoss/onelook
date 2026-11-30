"""Command line for onelook.

Exit status: 0 when the command succeeded and everything it checked holds,
1 when a check does not hold (``status``, ``verify``), 2 for usage errors
and problems onelook reports itself. ``onelook run`` exits with the status
of the command it ran.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from . import __version__
from ._errors import OnelookError
from .hashing import DEFAULT_IGNORE, fingerprint
from .ledger import LEDGER_NAME, BLIND, Ledger, fingerprint_config, record_run, seal, status
from .reporting import render_markdown, report, write_blocks
from .verification import verify


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" + ("" if count == 1 else "s")


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--ledger",
        default=LEDGER_NAME,
        metavar="FILE",
        help="ledger file (default: onelook.json in the current directory); "
        "recorded paths are relative to its directory",
    )
    parser = argparse.ArgumentParser(
        prog="onelook",
        description="Seal a blind test set, record the one run made against it, "
        "and check later whether a published number still corresponds to that "
        "code and that data.",
    )
    parser.add_argument("--version", action="version", version=f"onelook {__version__}")
    sub = parser.add_subparsers(dest="command_name", metavar="COMMAND", required=True)

    p = sub.add_parser("seal", parents=[common], help="record the hashes of a blind set")
    p.add_argument("name", metavar="NAME")
    p.add_argument("files", metavar="FILES", nargs="+", help="files, directories or globs")
    p.add_argument("--note", help="free text, for example who wrote the set")
    p.add_argument(
        "--new-version",
        action="store_true",
        help="seal changed files under an existing name; earlier versions are kept",
    )
    p.add_argument(
        "--exact",
        action="store_true",
        help="hash the bytes as they are (default: CRLF is hashed as LF)",
    )
    p.set_defaults(func=_seal)

    p = sub.add_parser(
        "fingerprint", parents=[common], help="hash the engine; --save records which paths it is"
    )
    p.add_argument(
        "paths",
        metavar="PATHS",
        nargs="*",
        help="files, directories or globs (default: the engine saved in the ledger)",
    )
    p.add_argument(
        "--ignore",
        action="append",
        default=[],
        metavar="PATTERN",
        help="ignore pattern, repeatable; added to " + ", ".join(DEFAULT_IGNORE),
    )
    p.add_argument("--exact", action="store_true", help="hash the bytes as they are")
    p.add_argument("--save", action="store_true", help="save PATHS as the engine in the ledger")
    p.add_argument("--list", action="store_true", help="also print each file and its hash")
    p.set_defaults(func=_fingerprint)

    p = sub.add_parser(
        "run",
        parents=[common],
        help="run an evaluation command against a sealed set and record it",
        usage="onelook run [-h] [--ledger FILE] [--metrics FILE] [--shell] "
        "[--tail N] NAME -- COMMAND...",
    )
    p.add_argument("name", metavar="NAME")
    p.add_argument("--metrics", metavar="FILE", help="JSON object the command writes")
    p.add_argument(
        "--shell",
        action="store_true",
        help="join COMMAND with spaces and give it to the system shell "
        "(on Windows, required for .bat and .cmd files)",
    )
    p.add_argument(
        "--tail",
        type=int,
        default=20,
        metavar="N",
        help="lines of output to keep in the ledger (default 20; 0 for none)",
    )
    p.set_defaults(func=_run)

    p = sub.add_parser("status", parents=[common], help="does everything still hold?")
    p.add_argument(
        "--strict",
        action="store_true",
        help="also fail when a set has repeat runs or a blind run that failed",
    )
    p.set_defaults(func=_status)

    p = sub.add_parser("report", parents=[common], help="paragraph and table for a README")
    p.add_argument("names", metavar="NAME", nargs="*", help="sets to report (default: all)")
    p.add_argument("--format", choices=("md", "json"), default="md")
    p.add_argument(
        "--write",
        metavar="FILE",
        help="insert or replace the report blocks in this Markdown file",
    )
    p.set_defaults(func=_report)

    p = sub.add_parser(
        "verify", parents=[common], help="recompute everything and test the README's claim"
    )
    p.add_argument(
        "--readme", metavar="FILE", help="default: README.md beside the ledger, if present"
    )
    p.set_defaults(func=_verify)
    return parser


# --------------------------------------------------------------------------


def _seal(args, _command) -> int:
    ledger = Ledger.load(args.ledger, create=True)
    result = seal(
        ledger,
        args.name,
        [os.path.abspath(f) for f in args.files],
        note=args.note,
        new_version=args.new_version,
        newlines="exact" if args.exact else "lf",
    )
    record = result.record
    size = _plural(len(record["files"]), "file")
    if record["items"] is not None:
        size += f", {_plural(record['items'], 'item')}"
    if result.created:
        print(f"sealed {args.name!r} version {record['version']}: {size}")
    else:
        print(
            f"{args.name!r} is already sealed with exactly these files "
            f"(version {record['version']}: {size}); nothing recorded"
        )
    print(f"set hash {record['set_hash']} (newlines: {record['newlines']})")
    for entry in record["files"]:
        print(f"  {entry['sha256']}  {entry['path']}")
    return 0


def _fingerprint(args, _command) -> int:
    if args.paths:
        ledger = Ledger.load(args.ledger, create=True)
        include = [ledger.pattern_for(os.path.abspath(p)) for p in args.paths]
        ignore = list(DEFAULT_IGNORE) + [p for p in args.ignore if p not in DEFAULT_IGNORE]
        newlines = "exact" if args.exact else "lf"
        result = fingerprint(ledger.root, include, ignore, newlines, exclude=(ledger.name,))
        if args.save:
            ledger.set_engine(include, ignore, newlines)
            ledger.save()
    else:
        if args.ignore or args.exact or args.save:
            raise OnelookError("--ignore, --exact and --save need PATHS")
        ledger = Ledger.load(args.ledger)
        result = fingerprint_config(ledger)
        include, ignore = ledger.engine["include"], ledger.engine.get("ignore", [])
    print(result.hash)
    print(
        f"{_plural(len(result.files), 'file')}; include: {', '.join(include)}; "
        f"ignore: {', '.join(ignore) or '(nothing)'}; newlines: {result.newlines}"
    )
    if args.list:
        for path, digest in result.files:
            print(f"  {digest}  {path}")
    if args.save:
        print(f"saved as the engine in {ledger.name}")
    return 0


def _echo(chunk: bytes) -> None:
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is not None:
        buffer.write(chunk)
    else:
        sys.stdout.write(chunk.decode("utf-8", "replace"))
    sys.stdout.flush()


def _run(args, command) -> int:
    if not command:
        raise OnelookError("give the evaluation command after '--', as in: onelook run NAME -- python evaluate.py")
    ledger = Ledger.load(args.ledger)
    recorded_before = len(ledger.runs)
    try:
        result = record_run(
            ledger,
            args.name,
            command,
            shell=args.shell,
            metrics_file=args.metrics,
            tail_lines=args.tail,
            echo=_echo,
        )
    except KeyboardInterrupt:
        sys.stdout.flush()
        if len(ledger.runs) > recorded_before:
            record = ledger.runs[-1]
            print(
                f"\nonelook: interrupted; recorded run {record['run']} of set "
                f"{args.name!r} (version {record['set_version']}) as "
                f"{'the blind run' if record['label'] == BLIND else 'a repeat'}, "
                "status interrupted",
                file=sys.stderr,
            )
        else:
            print("\nonelook: interrupted; nothing recorded", file=sys.stderr)
        return 130
    record = result.record
    if result.output and not result.output.endswith(b"\n"):
        print()
    where = f"run {record['run']} of set {args.name!r} (version {record['set_version']})"
    if record["label"] == BLIND:
        print(f"onelook: recorded {where} as the blind run")
    else:
        print(
            f"onelook: recorded {where} as a repeat; it is not blind, "
            "and the blind run stays on record"
        )
    if record["engine_changed_since_blind"]:
        print("onelook: the engine has changed since the blind run")
    if record.get("engine_config_changed_since_blind"):
        print(
            "onelook: the engine configuration differs from the blind run's; "
            "compared with the blind run's configuration, the engine files are "
            + ("different" if record["engine_changed_since_blind"] else "the same")
        )
    print(f"onelook: engine {record['engine_fingerprint']}, exit code {record['exit_code']}")
    failed = False
    if "metrics_error" in record:
        print(f"onelook: no metrics recorded: {record['metrics_error']}")
        failed = True
    elif record.get("metrics_file_unchanged"):
        print(
            f"onelook: warning: {record['metrics_file']} was not modified by the "
            "command; the recorded metrics may be stale"
        )
    sys.stdout.flush()
    code = record["exit_code"]
    if code != 0:
        return code if 0 < code < 256 else 1
    return 1 if failed else 0


def _status(args, _command) -> int:
    ledger = Ledger.load(args.ledger)
    current = status(ledger)
    if not current.sets:
        print("no sealed sets")
        return 0
    failing = 0
    for item in current.sets:
        parts = [
            "sealed files intact"
            if item.check.intact
            else f"sealed files CHANGED ({item.check.describe()})"
        ]
        strict_problem = False
        if not item.runs:
            parts.append("no runs")
        else:
            runs = "1 run (blind)" if not item.repeats else (
                f"{len(item.runs)} runs (1 blind, {item.repeats} repeat)"
            )
            parts.append(runs)
            if item.blind_run.get("status") == "interrupted":
                parts.append("blind run was interrupted")
            elif item.blind_run["exit_code"] != 0:
                parts.append(f"blind run exited with code {item.blind_run['exit_code']}")
            if item.engine_matches:
                parts.append("engine matches the blind run")
            elif item.engine_error:
                parts.append(f"engine CANNOT BE FINGERPRINTED ({item.engine_error})")
            else:
                parts.append("engine CHANGED since the blind run")
            if item.engine_config_differs:
                parts.append("engine configuration edited since the blind run")
            strict_problem = bool(item.repeats) or item.blind_run["exit_code"] != 0
        bad = not item.ok or (args.strict and strict_problem)
        failing += bad
        print(f"{'FAIL' if bad else 'ok':<4}  {item.name} (v{item.version}): " + "; ".join(parts))
    if failing:
        print(f"{failing} of {_plural(len(current.sets), 'set')} no longer hold{'s' if failing == 1 else ''}")
        return 1
    return 0


def _report(args, _command) -> int:
    ledger = Ledger.load(args.ledger)
    reports = report(ledger, args.names)
    if args.write:
        if args.format != "md":
            raise OnelookError("--write produces Markdown; drop --format json")
        for line in write_blocks(args.write, reports):
            print(f"{args.write}: {line}")
        return 0
    if args.format == "json":
        print(json.dumps({"onelook": 1, "sets": reports}, indent=2, ensure_ascii=False))
    else:
        sys.stdout.write(render_markdown(reports))
    return 0


def _verify(args, _command) -> int:
    ledger = Ledger.load(args.ledger)
    result = verify(ledger, args.readme)
    for tag, text in result.lines:
        print(f"{tag:<4}  {text}")
    if result.ok:
        print(
            "verified: the README's report is accurate for this checkout"
            if result.blocks
            else "verified: every sealed set is intact and the engine matches each blind run"
        )
        return 0
    print("NOT verified")
    return 1


def main(argv: list[str] | None = None) -> int:
    # Reports and file names may hold any script; a redirected stream on
    # Windows would otherwise use the ANSI code page and fail on them.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    argv = list(sys.argv[1:] if argv is None else argv)
    command = None
    if "--" in argv:
        split = argv.index("--")
        argv, command = argv[:split], argv[split + 1 :]
    parser = build_parser()
    args = parser.parse_args(argv)
    if command is not None and args.command_name != "run":
        parser.error("'--' is only used by `onelook run`")
    try:
        return args.func(args, command)
    except OnelookError as exc:
        print(f"onelook: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
