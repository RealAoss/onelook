# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project
uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

The definition of the file hash, the set hash and the engine fingerprint is
part of the public interface: a change to it would invalidate existing
ledgers and would come with a new header line and a new ledger format
number.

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
