# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project
uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

The definition of the file hash, the set hash and the engine fingerprint is
part of the public interface: a change to it would invalidate existing
ledgers and would come with a new header line and a new ledger format
number.

## 0.1.3 - 2026-11-30

Bug fixes for Windows.

- `onelook run` sets `PYTHONIOENCODING=utf-8` for the evaluation command
  (unless you set it yourself). A Python script on Windows that printed
  Arabic, CJK or other text outside the ANSI code page crashed when its output
  went through onelook's pipe, and that crash was recorded as the blind run.
- The CLI writes UTF-8 when its output is redirected (`onelook report >
  report.md`). It crashed with UnicodeEncodeError on a non-ASCII note or file
  name, and the exit code 1 looked like a failed check.
- Package metadata lists the supported Python versions; CI tests Python 3.10
  to 3.14.

## 0.1.2 - 2026-11-30

Published on PyPI: `pip install onelook`. No code changes; this release adds the
workflow that builds the package and uploads it from GitHub releases.

## 0.1.1 - 2026-11-29

### Fixed

- An interrupted run (Ctrl-C after the command had started) was not
  recorded, and the next run was labelled `blind`, although the README says
  a run is recorded whatever the command's exit status. The command is now
  stopped and the run recorded with `"status": "interrupted"`, keeping its
  number and label; the exception is raised again and `onelook run` exits
  with 130. Every run record now has a `status` (`completed` or
  `interrupted`), and the ledger is flushed to disk before it is renamed
  into place.
- On Windows, a `.bat` or `.cmd` command was run through `cmd.exe` even
  without `--shell`, so arguments such as `x&echo` were interpreted by
  `cmd.exe`. Such a command is now refused unless `--shell` is given, and
  the README says so.
- After a change to the engine configuration alone (for example
  `fingerprint --save` with a different ignore list), the next run was
  reported as "engine changed" while the same report said the engine files
  matched. A run whose configuration differs from the blind run's is now
  compared using its code fingerprinted with the blind run's configuration
  (recorded as `engine_fingerprint_with_blind_config`), and the
  configuration change is recorded (`engine_config_changed_since_blind`)
  and reported in a separate sentence.

Tested on Windows with Python 3.14 only.

## [0.1.0] - 2026-11-24

First release.

### Added

- Ledger file `onelook.json` (format 1): plain JSON, records only appended.
- `onelook seal`: SHA-256, size and item count per file; note; refusal to
  re-seal changed content; `--new-version` with history; `--exact` newline
  mode.
- `onelook fingerprint`: engine fingerprint over paths and contents,
  independent of path separator and (by default) of CRLF versus LF; include
  and ignore patterns saved in the ledger.
- `onelook run`: verifies the seal, fingerprints the engine, runs a command
  without a shell (`--shell` to opt in), records exit status, output digest
  and tail, and optional metrics JSON. First run labelled `blind`, later
  runs `repeat`; engine changes after the blind run are flagged.
- `onelook status`: per-set summary with exit status for CI; `--strict`.
- `onelook report`: Markdown or JSON; `--write` to update a README in place.
- `onelook verify`: ledger consistency, recomputed hashes, and comparison of
  the README's report blocks with a regenerated report.
- `onelook.metrics`: confusion counts, precision, recall, F1, accuracy,
  best-F1 threshold search with a tuned-on-same-data flag, Wilson
  intervals, false positive and false negative lists, CSV and JSONL input.
- Library API: `Ledger`, `seal`, `fingerprint`, `record_run`, `status`,
  `check_set`, `check_ledger`, `report`, `verify`.
