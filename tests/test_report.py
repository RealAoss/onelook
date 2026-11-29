import json
import os
import sys
import unittest

from _support import BLIND_CSV, ProjectCase

from onelook import (
    Ledger,
    OnelookError,
    check_ledger,
    record_run,
    render_markdown,
    report,
    seal,
    verify,
)
from onelook.reporting import (
    CAVEAT,
    extract_blocks,
    flatten,
    format_value,
    render_block,
    write_blocks,
)

T1 = "2026-01-01T10:00:00Z"
T2 = "2026-01-02T10:00:00Z"
T3 = "2026-01-03T10:00:00Z"
BETTER_MATCHER = 'def predict(text):\n    return "a" in text or "e" in text\n'


class ReportCase(ProjectCase):
    def setUp(self):
        super().setUp()
        self.ledger = Ledger.load(self.root, create=True)
        seal(self.ledger, "blind", ["blind.csv"], note="written by a colleague", now=T1)
        self.ledger.set_engine(["engine"])
        self.ledger.save()

    def run_once(self, now, command=None):
        return record_run(
            self.ledger,
            "blind",
            command or self.command,
            metrics_file="metrics.json" if command is None else None,
            cwd=self.root,
            now=now,
        ).record

    def facts(self):
        return report(self.ledger)[0]

    def text(self):
        return self.facts()["text"]


class WordingTests(ReportCase):
    def test_sealed_but_never_run(self):
        text = self.text()
        self.assertIn(
            "Sealed set `blind`: 1 file, 4 items, sealed 2026-01-01 "
            "(note: written by a colleague).",
            text,
        )
        self.assertIn("No run has been recorded against this set", text)
        self.assertNotIn("blind run", text)
        self.assertIsNone(self.facts()["table"])
        self.assertTrue(text.endswith(CAVEAT))

    def test_one_run_engine_unchanged(self):
        run = self.run_once(T2)
        text = self.text()
        self.assertIn("It has been run once, on 2026-01-02; that run is the blind run.", text)
        self.assertIn("Blind-run numbers: accuracy 0.75, n 4.", text)
        self.assertIn(
            f"The engine fingerprint at the blind run was `{run['engine_fingerprint'][:12]}`; "
            "the engine files in this checkout match it.",
            text,
        )
        self.assertIn("The sealed files are unchanged since sealing", text)
        self.assertNotIn("repeat", text)
        self.assertNotIn("different", text)
        self.assertTrue(text.endswith(CAVEAT))

    def test_one_run_engine_changed_since(self):
        self.run_once(T2)
        self.write("engine/matcher.py", BETTER_MATCHER)
        facts = self.facts()
        self.assertIn(
            "the engine files in this checkout have a different fingerprint", facts["text"]
        )
        self.assertIn("describe earlier code, not this checkout", facts["text"])
        self.assertNotIn("match it", facts["text"])
        self.assertFalse(facts["engine_matches_blind_run"])
        self.assertFalse(facts["holds"])
        # No run measured the new code, so no run is blamed for it.
        self.assertNotIn("The engine was changed after the blind run", facts["text"])

    def test_repeat_runs_same_engine(self):
        for now in (T1, T2, T3):
            self.run_once(now)
        text = self.text()
        self.assertIn("It has been run 3 times; only run 1, on 2026-01-01, is blind.", text)
        self.assertIn(
            "The latest run is run 3 of the same set, a repeat, and is not blind: "
            "accuracy 0.75, n 4; the first-run numbers were accuracy 0.75, n 4.",
            text,
        )
        self.assertNotIn("once", text)
        self.assertNotIn("that run is the blind run", text)
        self.assertIn("the engine files in this checkout match it", text)

    def test_engine_configuration_change_alone_is_not_an_engine_change(self):
        self.write("engine/notes.txt", "scratch notes\n")
        self.run_once(T1)
        # Only the configuration changes: notes.txt is now ignored. No code changes.
        self.ledger.set_engine(["engine"], ignore=["*.txt"])
        self.ledger.save()
        second = self.run_once(T2)
        self.assertFalse(second["engine_changed_since_blind"])
        self.assertTrue(second["engine_config_changed_since_blind"])
        self.assertEqual(second["engine_fingerprint_with_blind_config"],
                         self.ledger.runs[0]["engine_fingerprint"])
        facts = self.facts()
        text = facts["text"]
        self.assertIn("the engine files in this checkout match it", text)
        self.assertNotIn("The engine was changed after the blind run", text)
        self.assertNotIn("different code", text)
        self.assertEqual(facts["runs_with_changed_engine"], [])
        self.assertEqual(facts["runs_with_changed_engine_config"], [2])
        self.assertIn(
            "The engine configuration (which files count as the engine) was edited after "
            "the blind run: run 2 used a different configuration; compared with the blind "
            "run's configuration, run 2 measured the same engine files as the blind run.",
            text,
        )
        self.assertTrue(facts["holds"])
        self.assertEqual(check_ledger(self.ledger), [])
        # A real code change after a configuration change is still caught.
        self.write("engine/matcher.py", BETTER_MATCHER)
        third = self.run_once(T3)
        self.assertTrue(third["engine_changed_since_blind"])
        facts = self.facts()
        self.assertEqual(facts["runs_with_changed_engine"], [3])
        self.assertIn("run 3 measured different code", facts["text"])
        self.assertIn("runs 2-3 used a different configuration", facts["text"])
        self.assertIn("run 2 measured the same engine files", facts["text"])

    def test_interrupted_blind_run_is_reported(self):
        def interrupt(_chunk):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            record_run(self.ledger, "blind",
                       [sys.executable, "-c", "print('partial', flush=True)"],
                       cwd=self.root, now=T1, echo=interrupt)
        self.run_once(T2)
        facts = self.facts()
        self.assertIn("The blind run was interrupted before the command finished.",
                      facts["text"])
        self.assertEqual(facts["blind_run"]["status"], "interrupted")
        self.assertEqual(facts["repeat_runs"][0]["status"], "completed")

    def test_repeat_runs_after_engine_change(self):
        self.run_once(T1)
        self.write("engine/matcher.py", BETTER_MATCHER)
        self.run_once(T2)
        self.run_once(T3)
        facts = self.facts()
        text = facts["text"]
        self.assertIn("Blind-run numbers: accuracy 0.75, n 4.", text)
        self.assertIn(
            "not blind: accuracy 1, n 4; the first-run numbers were accuracy 0.75, n 4.", text
        )
        self.assertIn(
            "The engine was changed after the blind run: runs 2-3 measured different code.", text
        )
        self.assertIn("describe earlier code, not this checkout", text)
        self.assertEqual(facts["runs_with_changed_engine"], [2, 3])

    def test_single_changed_run_is_singular(self):
        self.run_once(T1)
        self.write("engine/matcher.py", BETTER_MATCHER)
        self.run_once(T2)
        self.assertIn("run 2 measured different code.", self.text())

    def test_blind_run_that_failed_without_metrics(self):
        self.run_once(T1, command=[sys.executable, "-c", "raise SystemExit(4)"])
        text = self.text()
        self.assertIn("The blind run exited with code 4.", text)
        self.assertIn("The blind run recorded no metrics.", text)
        self.assertNotIn("Blind-run numbers", text)

    def test_failed_blind_run_then_working_repeat(self):
        self.run_once(T1, command=[sys.executable, "-c", "raise SystemExit(4)"])
        self.run_once(T2)
        self.assertIn(
            "not blind: accuracy 0.75, n 4; the first-run numbers were not recorded.",
            self.text(),
        )

    def test_changed_sealed_files(self):
        self.run_once(T1)
        self.write("blind.csv", BLIND_CSV.replace("cherry,1", "cherry,0"))
        facts = self.facts()
        self.assertIn(
            "The sealed files have changed since sealing (changed: blind.csv), so the "
            "recorded numbers do not describe the files in this checkout.",
            facts["text"],
        )
        self.assertNotIn("unchanged since sealing", facts["text"])
        self.assertFalse(facts["intact"])
        self.assertFalse(facts["holds"])

    def test_new_version_mentions_the_replaced_one(self):
        self.run_once(T1)
        self.run_once(T2)
        self.write("blind.csv", BLIND_CSV + "date,1\n")
        seal(self.ledger, "blind", ["blind.csv"], new_version=True, now=T2)
        self.run_once(T3)
        text = self.text()
        self.assertIn("Sealed set `blind` (version 2): 1 file, 5 items, sealed 2026-01-02.", text)
        self.assertIn(
            "Version 1 of this set was sealed 2026-01-01 and run twice before it was replaced.",
            text,
        )
        self.assertIn("It has been run once, on 2026-01-03; that run is the blind run.", text)

    def test_engine_removed(self):
        self.run_once(T1)
        os.remove(self.path("engine/matcher.py"))
        self.assertIn("it cannot be recomputed in this checkout", self.text())


class TableAndFormatTests(ReportCase):
    def test_markdown_table_lists_every_run(self):
        first = self.run_once(T1)
        self.write("engine/matcher.py", BETTER_MATCHER)
        second = self.run_once(T2)
        lines = render_markdown(report(self.ledger)).splitlines()
        self.assertEqual(lines[0], "<!-- onelook:begin blind -->")
        self.assertEqual(lines[-1], "<!-- onelook:end blind -->")
        self.assertIn("| run | label | date | exit | engine | accuracy | n |", lines)
        self.assertIn(
            f"| 1 | blind | 2026-01-01 | 0 | `{first['engine_fingerprint'][:12]}` | 0.75 | 4 |",
            lines,
        )
        self.assertIn(
            f"| 2 | repeat | 2026-01-02 | 0 | `{second['engine_fingerprint'][:12]}` | 1 | 4 |",
            lines,
        )

    def test_report_is_deterministic(self):
        self.run_once(T1)
        self.assertEqual(
            render_markdown(report(self.ledger)),
            render_markdown(report(Ledger.load(self.root))),
        )

    def test_json_facts(self):
        self.run_once(T1)
        self.run_once(T2)
        facts = json.loads(json.dumps(self.facts()))
        self.assertEqual(facts["set"], "blind")
        self.assertEqual(facts["run_count"], 2)
        self.assertEqual(facts["blind_run"]["label"], "blind")
        self.assertEqual(facts["blind_run"]["metrics"], {"accuracy": 0.75, "n": 4})
        self.assertEqual([r["label"] for r in facts["repeat_runs"]], ["repeat"])
        self.assertTrue(facts["engine_matches_blind_run"])
        self.assertTrue(facts["intact"])
        self.assertEqual(len(facts["set_hash"]), 64)

    def test_flatten_and_format(self):
        flat = flatten({"f1": 0.83333, "by": {"en": 1.0, "de": None}, "ok": True, "rows": [1]})
        self.assertEqual(flat, {"f1": 0.83333, "by.en": 1.0, "by.de": None, "ok": True})
        self.assertEqual(
            [format_value(v) for v in (0.83333, 1.0, None, True, 12, "a")],
            ["0.8333", "1", "-", "true", "12", "a"],
        )

    def test_runs_with_different_metric_keys(self):
        self.run_once(T1, command=[sys.executable, "-c", "pass"])
        self.run_once(T2)
        table = self.facts()["table"]
        self.assertEqual(table["columns"][-2:], ["accuracy", "n"])
        self.assertEqual(table["rows"][0][-2:], ["-", "-"])

    def test_named_and_unknown_sets(self):
        self.assertEqual([f["set"] for f in report(self.ledger, ["blind"])], ["blind"])
        with self.assertRaises(OnelookError):
            report(self.ledger, ["other"])


class VerifyTests(ReportCase):
    def readme(self, text):
        return self.write("README.md", text)

    def published(self):
        return "# Project\n\nResults:\n\n" + render_markdown(report(self.ledger)) + "\nMore text.\n"

    def test_without_readme_it_checks_ledger_and_files(self):
        self.run_once(T1)
        result = verify(self.ledger)
        self.assertTrue(result.ok)
        self.assertEqual(result.blocks, 0)
        self.assertIsNone(result.readme)

    def test_without_readme_engine_change_fails(self):
        self.run_once(T1)
        self.write("engine/matcher.py", BETTER_MATCHER)
        result = verify(self.ledger)
        self.assertFalse(result.ok)
        self.assertTrue(any(tag == "FAIL" and "engine differs" in text for tag, text in result.lines))

    def test_without_readme_set_change_fails(self):
        self.run_once(T1)
        self.write("blind.csv", BLIND_CSV + "date,1\n")
        self.assertFalse(verify(self.ledger).ok)

    def test_accurate_readme_is_confirmed(self):
        self.run_once(T1)
        self.readme(self.published())
        result = verify(self.ledger)
        self.assertTrue(result.ok)
        self.assertEqual(result.blocks, 1)

    def test_readme_with_crlf_is_confirmed(self):
        self.run_once(T1)
        self.readme(self.published().replace("\n", "\r\n"))
        self.assertTrue(verify(self.ledger).ok)

    def test_readme_goes_stale_when_the_engine_changes(self):
        self.run_once(T1)
        self.readme(self.published())
        self.write("engine/matcher.py", BETTER_MATCHER)
        result = verify(self.ledger)
        self.assertFalse(result.ok)
        self.assertTrue(any("does not match" in text for _, text in result.lines))

    def test_readme_goes_stale_after_a_repeat_run(self):
        self.run_once(T1)
        self.readme(self.published())
        self.run_once(T2)
        self.assertFalse(verify(self.ledger).ok)

    def test_readme_that_admits_the_change_is_confirmed(self):
        self.run_once(T1)
        self.write("engine/matcher.py", BETTER_MATCHER)
        self.readme(self.published())
        result = verify(self.ledger)
        self.assertTrue(result.ok)
        self.assertTrue(any(tag == "note" and "engine differs" in text for tag, text in result.lines))

    def test_edited_number_in_readme_is_refuted(self):
        self.run_once(T1)
        self.readme(self.published().replace("0.75", "0.95"))
        result = verify(self.ledger)
        self.assertFalse(result.ok)
        self.assertTrue(any("0.95" in text for _, text in result.lines))

    def test_block_for_unknown_set_is_refuted(self):
        self.run_once(T1)
        self.readme(self.published().replace("blind -->", "other -->"))
        self.assertFalse(verify(self.ledger).ok)

    def test_named_readme_without_block_fails_default_one_does_not(self):
        self.run_once(T1)
        path = self.readme("# Project\n\nNo report here.\n")
        self.assertTrue(verify(self.ledger).ok)
        self.assertFalse(verify(self.ledger, path).ok)
        with self.assertRaises(OnelookError):
            verify(self.ledger, self.path("ABSENT.md"))

    def test_hand_edited_ledger_is_refuted(self):
        self.run_once(T1)
        self.run_once(T2)
        self.ledger.runs[1]["label"] = "blind"
        result = verify(self.ledger)
        self.assertFalse(result.ok)
        self.assertTrue(result.lines[0][1].startswith("ledger:"))


class WriteBlocksTests(ReportCase):
    def test_append_then_update_in_place(self):
        path = self.write("README.md", "# Project\n\nIntro.\n")
        self.run_once(T1)
        self.assertEqual(
            write_blocks(path, report(self.ledger)), ["appended a block for 'blind'"]
        )
        self.assertTrue(verify(self.ledger).ok)
        with open(path, encoding="utf-8") as handle:
            text = handle.read() + "\nFooter.\n"
        self.write("README.md", text)
        self.run_once(T2)
        self.assertFalse(verify(self.ledger).ok)
        self.assertEqual(
            write_blocks(path, report(self.ledger)), ["updated the block for 'blind'"]
        )
        self.assertTrue(verify(self.ledger).ok)
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        self.assertTrue(text.startswith("# Project\n\nIntro.\n"))
        self.assertTrue(text.endswith("\nFooter.\n"))
        self.assertEqual(len(extract_blocks(text)), 1)
        self.assertIn("| 2 | repeat |", text)

    def test_keeps_crlf_line_endings(self):
        path = self.write("README.md", "# Project\r\n")
        write_blocks(path, report(self.ledger))
        with open(path, "rb") as handle:
            raw = handle.read()
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))

    def test_block_round_trip(self):
        block = render_block(self.facts())
        self.assertEqual(extract_blocks("before\n" + block + "\nafter"), [("blind", block)])


if __name__ == "__main__":
    unittest.main()
