# onelook

[![PyPI](https://img.shields.io/pypi/v/onelook)](https://pypi.org/project/onelook/) [![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](https://pypi.org/project/onelook/) [![CI](https://github.com/RealAoss/onelook/actions/workflows/ci.yml/badge.svg)](https://github.com/RealAoss/onelook/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

A small tool that keeps accuracy numbers honest. It seals a blind test set,
records the one run made against it together with a fingerprint of the code
that was measured, and can afterwards tell anyone whether a published number
still corresponds to that code and that data.

Python 3.10 or later, standard library only.

```
pip install onelook
```

## The problem

You build a matcher, a classifier or a heuristic. You have a test set. You
run it, look at the misses, fix a few, run it again. After some rounds of
this the number is good and it goes into the README as "accuracy on the test
set". By then the test set has been used for tuning, and the number says
more about how well the code was fitted to those examples than about how it
will do on new ones.

The remedy is a matter of discipline, not of software: tune on one set,
measure once on another that you have not looked at, and then leave the code
alone. onelook does not make anyone follow that. It makes the protocol cheap
to follow, and it makes departures from it visible:

- the blind set is sealed by hash, so editing it afterwards shows;
- every run against it is recorded, the first as `blind` and every later one
  as `repeat`, and none is ever removed;
- each run stores a fingerprint of the code that was measured, so "the code
  has changed since the number was taken" is a fact anyone can check;
- the report for the README is generated from those records and says what
  they say, including the unflattering cases.

## Two-minute walkthrough

<!-- walkthrough:begin -->

A matcher that decides whether two company names mean the same company, and
a blind set of eight labelled pairs written by someone who has not seen the
matcher.

<!-- file: matcher.py -->
```python
def score(a, b):
    """Share of words the two names have in common."""
    x, y = set(a.lower().split()), set(b.lower().split())
    return len(x & y) / len(x | y)
```

<!-- file: blind.csv -->
```
id,a,b,gold
1,Alder Corp,ALDER Corp,1
2,Alder Corp,Birch Corp,0
3,Cedar Inc,Cedar Incorporated,1
4,Dogwood,Dogwood LLC,1
5,Elm Street Ltd,Elm Street Ltd,1
6,Fir Industries,Gum Enterprises,0
7,Hazel,Hazel Search,0
8,Ivy Co,Ivy Company,1
```

The evaluation script is yours. onelook only runs it. This one uses the
scoring helpers that come with onelook, prints every miss, and writes the
numbers to a JSON file.

<!-- file: evaluate.py -->
```python
import csv
import json

from onelook import metrics
from matcher import score

THRESHOLD = 0.5  # chosen on the dev set, before the blind set was written

with open("blind.csv", newline="", encoding="utf-8") as f:
    items = [
        metrics.Item(gold=row["gold"] == "1", score=score(row["a"], row["b"]), id=row["id"])
        for row in csv.DictReader(f)
    ]

result = metrics.score_at(items, THRESHOLD)
misses = metrics.errors(items, THRESHOLD)
for item in misses.false_positives:
    print("false positive: pair", item.id)
for item in misses.false_negatives:
    print("false negative: pair", item.id)

with open("metrics.json", "w", encoding="utf-8") as f:
    json.dump(
        {"n": result.n, "precision": result.precision, "recall": result.recall, "f1": result.f1},
        f,
    )
```

Seal the blind set and say which files are the engine:

```console
$ onelook seal blind blind.csv --note "written by a colleague who has not seen matcher.py"
sealed 'blind' version 1: 1 file, 8 items
set hash 9294ed6a5fe6bf594c51ee762f1f2ad0fa62f5e557c018ecc61d4cb06c6fd31c (newlines: lf)
  4c5f2c90f1f7901802d82475982f0a62e964c015e24d976fa005ab7d1392bf5f  blind.csv
$ onelook fingerprint matcher.py --save
22326629048b37c8eb2e05ce993df32b4bb2bded3d38eeaba758084456cb461d
1 file; include: matcher.py; ignore: .git, __pycache__, *.pyc; newlines: lf
saved as the engine in onelook.json
```

Both commands wrote to `onelook.json`, the ledger. Commit it. Now make the
one run:

```console
$ onelook run blind --metrics metrics.json -- python evaluate.py
false positive: pair 7
false negative: pair 3
false negative: pair 8
onelook: recorded run 1 of set 'blind' (version 1) as the blind run
onelook: engine 22326629048b37c8eb2e05ce993df32b4bb2bded3d38eeaba758084456cb461d, exit code 0
$ onelook status
ok    blind (v1): sealed files intact; 1 run (blind); engine matches the blind run
```

The paragraph and table for the README:

```console
$ onelook report
<!-- onelook:begin blind -->
Sealed set `blind`: 1 file, 8 items, sealed 2026-11-24 (note: written by a colleague who has not seen matcher.py). The sealed files are unchanged since sealing (set hash `9294ed6a5fe6`). It has been run once, on 2026-11-24; that run is the blind run. Blind-run numbers: n 8, precision 0.75, recall 0.6, f1 0.6667. The engine fingerprint at the blind run was `22326629048b`; the engine files in this checkout match it. onelook records which files and which code each run measured; it cannot show that the set was unseen while the code was written.

| run | label | date | exit | engine | n | precision | recall | f1 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | blind | 2026-11-24 | 0 | `22326629048b` | 8 | 0.75 | 0.6 | 0.6667 |

<!-- onelook:end blind -->
```

Now the thing the protocol forbids. Having seen the misses, change the
matcher so that `Inc` matches `Incorporated`:

<!-- file: matcher.py -->
```python
def score(a, b):
    """Share of words that match, where a word also matches its abbreviation."""
    x, y = a.lower().split(), b.lower().split()
    same = sum(1 for w in x if any(v.startswith(w) or w.startswith(v) for v in y))
    return same / max(len(x), len(y))
```

<!-- exit: 1 -->
```console
$ onelook status
FAIL  blind (v1): sealed files intact; 1 run (blind); engine CHANGED since the blind run
1 of 1 set no longer holds
```

`status` exits with 1, which is what a CI job needs. Running the evaluation
again is allowed, but it is recorded for what it is:

```console
$ onelook run blind --metrics metrics.json -- python evaluate.py
false positive: pair 2
false positive: pair 7
onelook: recorded run 2 of set 'blind' (version 1) as a repeat; it is not blind, and the blind run stays on record
onelook: the engine has changed since the blind run
onelook: engine 6ef60a912005a344cd31725b7327b6d2bc90315961c3397ce71bb812ab5acacd, exit code 0
$ onelook report
<!-- onelook:begin blind -->
Sealed set `blind`: 1 file, 8 items, sealed 2026-11-24 (note: written by a colleague who has not seen matcher.py). The sealed files are unchanged since sealing (set hash `9294ed6a5fe6`). It has been run twice; only run 1, on 2026-11-24, is blind. Blind-run numbers: n 8, precision 0.75, recall 0.6, f1 0.6667. The latest run is run 2 of the same set, a repeat, and is not blind: n 8, precision 0.7143, recall 1, f1 0.8333; the first-run numbers were n 8, precision 0.75, recall 0.6, f1 0.6667. The engine fingerprint at the blind run was `22326629048b`; the engine files in this checkout have a different fingerprint (`6ef60a912005`), so the blind-run numbers describe earlier code, not this checkout. The engine was changed after the blind run: run 2 measured different code. onelook records which files and which code each run measured; it cannot show that the set was unseen while the code was written.

| run | label | date | exit | engine | n | precision | recall | f1 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | blind | 2026-11-24 | 0 | `22326629048b` | 8 | 0.75 | 0.6 | 0.6667 |
| 2 | repeat | 2026-11-24 | 0 | `6ef60a912005` | 8 | 0.7143 | 1 | 0.8333 |

<!-- onelook:end blind -->
```

The F1 went up. The report still leads with the first number, and says why
the second one is not comparable. Put the report into the README and anyone
who clones the repository can check it:

```console
$ onelook report --write README.md
README.md: appended a block for 'blind'
$ onelook verify
ok    ledger is internally consistent (1 sealed set, 2 run records)
ok    set 'blind' (version 1): sealed files match their recorded hashes
note  set 'blind' (version 1): engine differs from the blind run's fingerprint
note  set 'blind' (version 1): 1 repeat run on record
ok    README.md: the report for 'blind' matches the ledger and the files here
verified: the README's report is accurate for this checkout
```

`verify` succeeded because the README now says what is true; the two `note`
lines show what that is. Had the README still carried the first report,
`verify` would have exited with 1 and printed the lines that differ.

"The report leads with the first number" is as far as the tool goes. The
second number is a repeat on tuned code, and the honest way to get a new
blind number for the new matcher is a new blind set.

<!-- walkthrough:end -->

## Commands

All commands read `onelook.json` in the current directory; `--ledger FILE`
names another one. Paths in the ledger are relative to the ledger's
directory.

### `onelook seal NAME FILES...`

Records, for each file: its path, SHA-256, size, and the number of items if
the format is recognised (`.csv` and `.tsv`: rows after the header;
`.jsonl` and `.ndjson`: non-blank lines; `.json`: length of a top-level
array). Also the time and an optional `--note`, for example who wrote the
set. `FILES` may be files, directories or globs.

- Sealing the same content again under the same name does nothing.
- Sealing different content under an existing name is refused.
- `--new-version` seals it as version 2 (3, ...). Earlier versions and their
  runs stay in the ledger, and the report mentions them.
- `--exact` hashes the bytes as they are. The default treats CRLF as LF, so
  that a checkout on Windows with line-ending conversion still verifies.

### `onelook fingerprint [PATHS...]`

Prints the fingerprint of the engine: one hash over the paths and contents
of the files that make up the code being measured.

- With `PATHS` (files, directories or globs) it hashes those. `--save`
  stores them in the ledger as the engine. `--ignore PATTERN` (repeatable)
  leaves files out; `.git`, `__pycache__` and `*.pyc` are always in the
  saved ignore list. `--exact` hashes bytes as they are.
- Without `PATHS` it uses the engine saved in the ledger.
- `--list` prints every file with its hash, which is how you find out what
  changed.

The engine configuration is the `engine` object in `onelook.json` and can
be edited by hand. Include everything that can change the number: code,
thresholds, prompt files, model weights. Do not include files the
evaluation writes.

### `onelook run NAME -- COMMAND...`

1. Re-hashes the sealed files. If they differ from the seal, it stops and
   records nothing.
2. Computes the engine fingerprint.
3. Runs `COMMAND` in the current directory, without a shell, and captures
   standard output and error together while passing them through.
   `--shell` joins the words with spaces and hands them to the system shell.
   On Windows, a `.bat` or `.cmd` file is always run by `cmd.exe`, which
   would interpret characters such as `&`, `|` and `>` in the arguments, so
   onelook refuses to run one without `--shell`; pass `--shell` only if you
   accept that `cmd.exe` interprets the command line, and quote the
   arguments yourself.
4. Reads `--metrics FILE` if given: a JSON object the command wrote.
5. Appends a run record: time, run number, label, set hash, engine
   fingerprint and configuration, command, exit code, duration, metrics, a
   SHA-256 of the output and its last 20 lines (`--tail N` changes that;
   `--tail 0` keeps none, which you want if the output quotes a set that is
   not public).

Run 1 against a sealed set is labelled `blind`. Every later run against the
same set is labelled `repeat`. If a later run measured different engine
files from run 1, the record says so. When the engine configuration was
edited after run 1 (for example a different ignore list), the two
fingerprints are not comparable, so the code of the later run is
fingerprinted again with run 1's configuration and that is compared; the
record and the report state the configuration change separately. Records
are appended and never rewritten or removed.

A run is recorded whatever the command's exit status, because a command
that crashed halfway may still have shown you results. That includes a run
you interrupt (Ctrl-C) once the command has started: the command is
stopped, the run is recorded with status `interrupted` and keeps its number
and label (an interrupted run 1 is the blind run), and `onelook run` exits
with 130. If you want to check
that the script starts at all, try it on the dev set first. `onelook run`
exits with the command's status, or with 1 if the command succeeded but the
metrics file was missing or not a JSON object. If the metrics file exists
but the command did not modify it, the metrics are recorded with a warning.

### `onelook status`

One line per sealed set: are the sealed files intact, how many runs, does
the engine still match the blind run. Exits 0 if everything holds and 1 if
a sealed set has changed or the engine differs from the one the blind run
measured. `--strict` also exits 1 when a set has repeat runs or its blind
run exited with a non-zero status.

The engine comparison uses the engine configuration stored in the blind
run's record, not the current one, so narrowing the configuration later
does not make changed code look unchanged.

### `onelook report [NAME...]`

Prints a paragraph and a table per sealed set, in Markdown, wrapped in
`<!-- onelook:begin NAME -->` and `<!-- onelook:end NAME -->` comments.
`--format json` prints the same facts as JSON (`--format md` is the
default). `--write FILE` puts the blocks into a Markdown file, replacing
blocks that are already there.

The report has no generation date in it; it depends only on the ledger and
the files, so it can be regenerated and compared.

### `onelook verify`

For a reader who has cloned the repository. It

1. checks that the ledger is internally consistent (run numbers in order,
   run 1 and only run 1 labelled `blind`, set hashes that follow from the
   file hashes, flags that agree with the fingerprints);
2. re-hashes every sealed file and re-fingerprints the engine;
3. finds the onelook blocks in `README.md` (or `--readme FILE`) and compares
   each with the report regenerated from the ledger and the files present.

It exits 0 when the README's report is exactly what onelook would write
now, and 1 otherwise, printing the differing lines. A README that correctly
says "the engine has changed" verifies; one that implies it has not is
refuted. If the README has no onelook block, `verify` falls back to the
test `status` makes. Naming a file with `--readme` that has no block is a
failure.

### Exit status

| status | meaning |
| --- | --- |
| 0 | done, and everything that was checked holds |
| 1 | a check does not hold (`status`, `verify`), or metrics could not be read (`run`) |
| 2 | usage error, or onelook refused: no ledger, unknown set, changed sealed set, re-seal without `--new-version`, a Windows `.bat`/`.cmd` command without `--shell` |
| 130 | `onelook run` was interrupted; the run was recorded as interrupted |
| other | from `onelook run`: the exit status of your command |

## Exactly what is hashed

**File hash.** SHA-256 of the file's bytes. In the default newline mode
`lf`, every CRLF pair (bytes `0D 0A`) is replaced by one LF (`0A`) before
hashing; a CR not followed by LF is left alone. In mode `exact` nothing is
replaced. The recorded size is the number of bytes hashed. The `lf` mode is
applied to every file, binary ones included; use `exact` if a `0D 0A`
sequence inside a binary file must count.

**Path.** Relative to the directory containing `onelook.json`, with `/` as
the separator on every operating system, in the case the file system
reports. No Unicode normalisation is applied.

**Set hash and engine fingerprint.** Both are the same construction over a
list of files: SHA-256 of

```
onelook-fingerprint-v1 LF
then, for each file in ascending order of path (by Unicode code point):
    path in UTF-8, one NUL byte, the 64 lowercase hex digits of the file hash, LF
```

So a fingerprint changes when a file's content changes, when a file is
added, removed or renamed, and when content moves between files. It does not
change with the operating system's path separator, with CRLF versus LF (in
`lf` mode), with file times or permissions, or with where the project
directory is.

**Which files.** A sealed set is the list of files found at sealing time.
The patterns given to `seal` are kept too: a file that matches them later
but is not in the list counts as added. The engine is whatever the `include`
patterns select at the moment of hashing, minus the `ignore` patterns. The
ledger file itself is never included. Directory symlinks are not followed.

**Patterns.** `*` matches within one path segment, `?` one character,
`[abc]` a character class, `[!abc]` its negation, and a segment that is
exactly `**` any number of segments, including none. A pattern selects a
file if it matches the file's path or a directory above it, so `src`
selects everything under `src`. Include patterns are anchored at the ledger
directory. An ignore pattern without `/` is compared with every segment, so
`__pycache__` and `*.pyc` apply at any depth. Backslashes in patterns are
read as `/`. Matching is case-sensitive on every operating system.

**What is not hashed.** The Python version, installed packages, environment
variables, random seeds, data the engine downloads, and anything outside the
engine patterns. If one of those can change the number, put it in a file and
put the file in the engine.

## Report wording

The report is assembled from sentences chosen by what the ledger and the
files show. These are the cases; the walkthrough above shows two complete
reports.

| situation | the report says |
| --- | --- |
| sealed, never run | "No run has been recorded against this set, so there is no number to report." |
| one run | "It has been run once, on DATE; that run is the blind run. Blind-run numbers: ..." |
| several runs | "It has been run 3 times; only run 1, on DATE, is blind. Blind-run numbers: ... The latest run is run 3 of the same set, a repeat, and is not blind: ...; the first-run numbers were ..." |
| blind run failed | "The blind run exited with code 1." and, if there are none, "The blind run recorded no metrics." |
| engine unchanged | "The engine fingerprint at the blind run was `...`; the engine files in this checkout match it." |
| engine changed since | "...; the engine files in this checkout have a different fingerprint (`...`), so the blind-run numbers describe earlier code, not this checkout." |
| a repeat measured changed code | "The engine was changed after the blind run: runs 2-3 measured different code." |
| only the engine configuration changed | "The engine configuration (which files count as the engine) was edited after the blind run: run 2 used a different configuration; compared with the blind run's configuration, run 2 measured the same engine files as the blind run." |
| blind run interrupted | "The blind run was interrupted before the command finished." |
| sealed files changed | "The sealed files have changed since sealing (changed: ...), so the recorded numbers do not describe the files in this checkout." |
| set was re-sealed | "Version 1 of this set was sealed DATE and run twice before it was replaced." |

Every report ends with the same sentence: "onelook records which files and
which code each run measured; it cannot show that the set was unseen while
the code was written."

Metrics are taken from the metrics JSON as written. Nested objects are
flattened to dotted keys, lists are left out, and floats are shown to four
significant digits.

## Scoring helpers

`onelook.metrics` is a small library for binary decisions. You do not have
to use it; `onelook run` accepts any command and any metrics JSON.

```python
>>> from onelook import metrics
>>> pairs = [(True, 0.9), (True, 0.4), (False, 0.6), (False, 0.1)]
>>> items = [metrics.Item(gold=gold, score=score) for gold, score in pairs]

>>> result = metrics.score_at(items, 0.5)      # positive when score >= 0.5
>>> result.confusion
Confusion(tp=1, fp=1, fn=1, tn=1)
>>> result.precision, result.recall, result.f1, result.accuracy
(0.5, 0.5, 0.5, 0.5)

>>> [item.score for item in metrics.errors(items, 0.5).all]   # every miss
[0.6, 0.4]

>>> low, high = metrics.wilson_interval(81, 263)   # 95% by default
>>> round(low, 4), round(high, 4)
(0.2553, 0.3662)
```

A baseline should be compared at its best threshold, not at yours.
`best_f1_threshold` finds it, and remembers which data it was found on:

```python
>>> from onelook import metrics
>>> pairs = [(True, 0.9), (True, 0.4), (False, 0.6), (False, 0.1)]
>>> items = [metrics.Item(gold=gold, score=score) for gold, score in pairs]
>>> choice = metrics.best_f1_threshold(items)
>>> choice.threshold, round(choice.result.f1, 3)
(0.4, 0.8)
>>> choice.result.threshold_tuned_on_same_data
True
>>> choice.result.warning
'threshold was chosen on the same data it is reported on; the result is the best any threshold reaches on this data, not an estimate for unseen data'

>>> other = [metrics.Item(gold=True, score=0.5), metrics.Item(gold=False, score=0.45)]
>>> metrics.score_at(other, choice).threshold_tuned_on_same_data
False
```

Pass the `choice` object, not `choice.threshold`: a bare number carries no
record of where it came from, and the flag is then `None`. The flag and the
warning are included in `result.to_dict()`, so they reach the metrics file
and the report.

Details:

- Undefined values are `None`, not 0: precision when nothing is predicted
  positive, recall when there are no gold positives, F1 when both, accuracy
  on empty input. `wilson_interval(0, 0)` is `None`.
- `best_f1_threshold` tries each distinct score as a threshold. Items with
  equal scores always fall on the same side. If several thresholds give the
  same F1, the highest is returned. With no gold positives the threshold is
  `None`.
- `wilson_interval` is the Wilson score interval without continuity
  correction. `result.interval("precision" | "recall" | "accuracy")` applies
  it; there is none for F1, which is not a simple proportion.
- `metrics.load_items(path)` reads `.csv` (with a header) or `.jsonl` with
  the fields `gold`, `score` and/or `pred`, and optionally `id` and `text`.
  `metrics.score_predictions(items)` scores by `pred` instead of a
  threshold.

## Library

The functions behind the commands can be called directly. Relative paths
are relative to the ledger's directory.

```python
>>> import sys
>>> from onelook import Ledger, seal, fingerprint, record_run, status
>>> ledger = Ledger.load("onelook.json", create=True)
>>> seal(ledger, "blind", ["blind.csv"], note="written by a colleague").created
True
>>> engine = ledger.set_engine(["matcher.py"])
>>> ledger.save()
>>> fingerprint(ledger.root, ["matcher.py"]).hash == fingerprint(ledger.root, ["*.py"], ignore=["evaluate.py"]).hash
True
>>> run = record_run(ledger, "blind", [sys.executable, "evaluate.py"], metrics_file="metrics.json")
>>> run.record["run"], run.record["label"], run.record["metrics"]["n"]
(1, 'blind', 8)
>>> status(ledger).ok
True
>>> again = record_run(ledger, "blind", [sys.executable, "evaluate.py"], metrics_file="metrics.json")
>>> again.record["run"], again.record["label"]
(2, 'repeat')
```

Also exported: `check_set`, `check_ledger`, `report`, `render_markdown`,
`verify`.

## What it does not do

- **It cannot know whether you looked.** A run labelled `blind` means "the
  first run recorded in this ledger against these exact files". If the
  author read the blind set, tuned against a copy of it, or evaluated
  without `onelook run`, the ledger looks the same. The label records a
  claim; it does not prove it.
- **It cannot stop anyone from editing the ledger.** `onelook.json` is a
  plain file. `verify` catches inconsistent edits, such as a renumbered run
  or a repeat relabelled as blind. A careful edit, or a deleted and
  recreated ledger, is invisible to onelook. The ledger is tamper-evident
  only together with version control history: commit it after sealing and
  after the blind run, and a reader can see when each record appeared and
  whether any was later changed.
- **A number from a repeat run is not blind**, however it was obtained and
  whatever the reason for the repeat. onelook will report it, labelled.
- **It does not check your evaluation.** It runs your command and stores
  the JSON the command wrote. Whether the script reads the sealed files,
  and whether its arithmetic is right, is up to you.
- **It does not capture the environment.** See "What is not hashed".
- **It does not judge the set.** Too small, too easy, unrepresentative, or
  overlapping with the dev set: none of that is visible to a hash.

## Protocol

The discipline onelook is built around. The tool helps with the items
marked with the command that covers them; the rest is on you.

1. **Keep a dev set for tuning.** Look at it as much as you like. Do not
   publish its numbers as test results.
2. **Have the blind set written by someone who has not seen the
   implementation**, or write it before the implementation exists. Whoever
   knows how the engine works will, without meaning to, write cases it
   handles.
3. **Seal it before anything is run on it** (`onelook seal`), and commit
   the ledger.
4. **Fix every choice beforehand**: thresholds, prompts, preprocessing.
   Declare the files that hold them as the engine
   (`onelook fingerprint --save`).
5. **Run the blind set once** (`onelook run`). Commit the ledger again.
6. **Freeze the engine afterwards.** If it must change, the old number no
   longer describes it (`onelook status` will say so), and a new number
   needs a new blind set: a re-run on the old one is a repeat.
7. **Give baselines their best threshold**
   (`metrics.best_f1_threshold`), so that your method is not flattered by a
   badly configured comparison, and say that the baseline's number is tuned
   on the reported set.
8. **List every miss** (`metrics.errors`). A reader learns more from the
   false positives and false negatives than from the third decimal.
9. **Report what happened** (`onelook report`), including repeats and
   changes, and let readers check it (`onelook verify`).

## Development

```
python -m unittest discover -s tests -v
```

The tests need no network and no installation; they include this README's
walkthrough and examples. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT. See [LICENSE](LICENSE).
