# Contributing

Thank you for considering a contribution. This is a small project with a
narrow purpose, and the test for a change is whether it keeps the tool
honest and simple, in that order.

## Setup

There is nothing to install. You need Python 3.10 or later.

```
git clone https://github.com/RealAoss/onelook
cd onelook
python -m unittest discover -s tests -v
```

To try the command line from a checkout, put `src` on `PYTHONPATH`:

```
PYTHONPATH=src python -m onelook --help
```

On Windows PowerShell, set `$env:PYTHONPATH = "src"` first.

## Ground rules

- **Standard library only.** No runtime dependencies and no test
  dependencies. Tests use `unittest`.
- **No network** in the code or the tests.
- **Tests work in temporary directories.** Use
  `tempfile.TemporaryDirectory()`; a test must never create `onelook.json`
  or anything else in the project folder.
- **Python 3.10 must keep working.** CI runs 3.10, 3.12 and 3.14 on Linux
  and Windows.
- **The README is tested.** The walkthrough between the
  `walkthrough:begin` and `walkthrough:end` comments is executed by
  `tests/test_readme.py`, and the printed output must match (dates aside).
  If you change what a command prints, update the README in the same
  change. Every command-line option must be mentioned in the README; a test
  checks that too.

## Things that need particular care

- **The hashing definition** (file hash, path form, combined hash) is
  described in `src/onelook/hashing.py` and in the README section "Exactly
  what is hashed". A change to it makes every existing ledger unverifiable.
  Do not change it in passing. If it must change, it needs a new header
  line, a new ledger format number, and a way to read old ledgers.
- **Records are never rewritten.** No feature may delete, reorder, relabel
  or hide a run or a sealed version. Features that make a repeat run look
  better than it is will be declined.
- **Report wording must be accurate in every case.** If you add a
  situation the report can be in, add its sentence to the table in the
  README, and a test in `tests/test_report.py` that checks the sentence
  appears in that case and not in the others.
- **Do not overstate.** The tool cannot show that a set was unseen or that
  the ledger was not edited. Documentation and messages must not suggest
  otherwise.

## Tests

Please add a test for every behaviour you add or fix. For the scoring
helpers, check against values computed by hand and say in a comment how
they were computed. Run the whole suite before sending a change:

```
python -m unittest discover -s tests -v
```

## Style

Plain, readable Python; type hints on public functions; docstrings that say
what a function guarantees. Messages and documentation in plain English,
without emojis or sales language.

## Reporting problems

Open an issue with the command you ran, what you expected, what happened,
your operating system and Python version, and, if you can share it, the
relevant part of `onelook.json`. A report that the tool said something
untrue about a ledger is treated as the most serious kind of bug.

## License

By contributing you agree that your contribution is licensed under the MIT
License, as in [LICENSE](LICENSE).
