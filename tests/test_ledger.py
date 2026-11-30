import hashlib
import json
import os
import sys
import unittest

from _support import BLIND_CSV, ProjectCase

from onelook import (
    Ledger,
    OnelookError,
    check_ledger,
    check_set,
    record_run,
    seal,
    status,
)

T1 = "2026-01-01T10:00:00Z"
T2 = "2026-01-02T10:00:00Z"
T3 = "2026-01-03T10:00:00Z"


class LedgerCase(ProjectCase):
    def setUp(self):
        super().setUp()
        self.ledger = Ledger.load(self.root, create=True)

    def reload(self):
        return Ledger.load(self.root)

    def prepare(self):
        """Seal blind.csv and configure the engine."""
        seal(self.ledger, "blind", ["blind.csv"], now=T1)
        self.ledger.set_engine(["engine"])
        self.ledger.save()

    def run_once(self, now, **kwargs):
        kwargs.setdefault("metrics_file", "metrics.json")
        return record_run(
            self.ledger, "blind", self.command, cwd=self.root, now=now, **kwargs
        ).record


class SealTests(LedgerCase):
    def test_seal_records_hash_size_items_time_and_note(self):
        result = seal(self.ledger, "blind", ["blind.csv"], note="written by R.", now=T1)
        self.assertTrue(result.created)
        record = result.record
        self.assertEqual(record["version"], 1)
        self.assertEqual(record["sealed_at"], T1)
        self.assertEqual(record["note"], "written by R.")
        self.assertEqual(record["newlines"], "lf")
        self.assertEqual(record["items"], 4)
        self.assertEqual(
            record["files"],
            [
                {
                    "path": "blind.csv",
                    "sha256": hashlib.sha256(BLIND_CSV.encode()).hexdigest(),
                    "size": len(BLIND_CSV),
                    "items": 4,
                }
            ],
        )

    def test_ledger_is_plain_json_on_disk(self):
        seal(self.ledger, "blind", ["blind.csv"], now=T1)
        with open(self.path("onelook.json"), "rb") as handle:
            raw = handle.read()
        self.assertNotIn(b"\r", raw)
        data = json.loads(raw)
        self.assertEqual(data["onelook"], 1)
        self.assertEqual(data["sets"]["blind"]["versions"][0]["sealed_at"], T1)
        self.assertEqual(self.reload().version("blind")["set_hash"],
                         self.ledger.version("blind")["set_hash"])

    def test_item_counts_by_format(self):
        self.write("set/a.jsonl", '{"x": 1}\n\n{"x": 2}\n')
        self.write("set/b.json", "[1, 2, 3]")
        self.write("set/c.tsv", "h1\th2\n1\t2\n")
        self.write("set/d.bin", b"\x00\x01")
        self.write("set/e.json", '{"not": "a list"}')
        record = seal(self.ledger, "mixed", ["set"], now=T1).record
        counts = {e["path"]: e["items"] for e in record["files"]}
        self.assertEqual(
            counts,
            {"set/a.jsonl": 2, "set/b.json": 3, "set/c.tsv": 1, "set/d.bin": None, "set/e.json": None},
        )
        self.assertIsNone(record["items"])  # not every file could be counted

    def test_sealing_the_same_content_again_changes_nothing(self):
        first = seal(self.ledger, "blind", ["blind.csv"], now=T1)
        again = seal(self.ledger, "blind", ["blind.csv"], now=T2)
        self.assertFalse(again.created)
        self.assertEqual(again.record, first.record)
        self.assertEqual(len(self.ledger.versions("blind")), 1)

    def test_resealing_changed_content_is_refused(self):
        seal(self.ledger, "blind", ["blind.csv"], now=T1)
        self.write("blind.csv", BLIND_CSV + "date,1\n")
        with self.assertRaises(OnelookError) as caught:
            seal(self.ledger, "blind", ["blind.csv"], now=T2)
        self.assertIn("--new-version", str(caught.exception))
        self.assertIn("changed: blind.csv", str(caught.exception))
        self.assertEqual(len(self.reload().versions("blind")), 1)

    def test_new_version_keeps_history(self):
        first = seal(self.ledger, "blind", ["blind.csv"], now=T1).record
        self.write("blind.csv", BLIND_CSV + "date,1\n")
        second = seal(self.ledger, "blind", ["blind.csv"], new_version=True, now=T2).record
        versions = self.reload().versions("blind")
        self.assertEqual([v["version"] for v in versions], [1, 2])
        self.assertEqual(versions[0], first)
        self.assertEqual(second["items"], 5)
        self.assertNotEqual(first["set_hash"], second["set_hash"])

    def test_changing_newline_mode_counts_as_a_change(self):
        seal(self.ledger, "blind", ["blind.csv"], now=T1)
        with self.assertRaises(OnelookError):
            seal(self.ledger, "blind", ["blind.csv"], newlines="exact", now=T2)

    def test_globs_directories_and_absolute_paths(self):
        self.write("data/x.csv", "a\n1\n")
        self.write("data/y.csv", "a\n1\n2\n")
        self.write("data/skip.txt", "no")
        by_glob = seal(self.ledger, "g", ["data/*.csv"], now=T1).record
        self.assertEqual([e["path"] for e in by_glob["files"]], ["data/x.csv", "data/y.csv"])
        self.assertEqual(by_glob["items"], 3)
        by_dir = seal(self.ledger, "d", [self.path("data")], now=T1).record
        self.assertEqual(len(by_dir["files"]), 3)

    def test_bad_requests(self):
        for name, files in [
            ("has space", ["blind.csv"]),
            ("blind", []),
            ("blind", ["absent.csv"]),
            ("blind", [os.path.join(self.root, "..", "elsewhere.csv")]),
        ]:
            with self.assertRaises(OnelookError):
                seal(self.ledger, name, files)
        self.assertFalse(os.path.exists(self.path("onelook.json")))

    def test_the_ledger_itself_is_never_sealed(self):
        self.ledger.save()
        record = seal(self.ledger, "everything", ["."], now=T1).record
        self.assertNotIn("onelook.json", [e["path"] for e in record["files"]])


class TamperTests(LedgerCase):
    def test_untouched_set_is_intact(self):
        seal(self.ledger, "blind", ["blind.csv"], now=T1)
        check = check_set(self.ledger, "blind")
        self.assertTrue(check.intact)
        self.assertEqual(check.describe(), "unchanged")

    def test_content_change(self):
        seal(self.ledger, "blind", ["blind.csv"], now=T1)
        self.write("blind.csv", BLIND_CSV.replace("cherry,1", "cherry,0"))
        check = check_set(self.ledger, "blind")
        self.assertFalse(check.intact)
        self.assertEqual(check.changed, ("blind.csv",))

    def test_removed_file(self):
        seal(self.ledger, "blind", ["blind.csv"], now=T1)
        os.remove(self.path("blind.csv"))
        check = check_set(self.ledger, "blind")
        self.assertFalse(check.intact)
        self.assertEqual(check.missing, ("blind.csv",))

    def test_added_file_in_a_sealed_directory(self):
        self.write("set/a.csv", "h\n1\n")
        seal(self.ledger, "s", ["set"], now=T1)
        self.write("set/extra.csv", "h\n2\n")
        check = check_set(self.ledger, "s")
        self.assertFalse(check.intact)
        self.assertEqual(check.added, ("set/extra.csv",))
        self.assertEqual(check.describe(), "added: set/extra.csv")

    def test_added_file_matching_a_sealed_glob(self):
        self.write("set/a.csv", "h\n1\n")
        seal(self.ledger, "s", ["set/*.csv"], now=T1)
        self.write("set/notes.txt", "not part of the set")
        self.assertTrue(check_set(self.ledger, "s").intact)
        self.write("set/b.csv", "h\n2\n")
        self.assertEqual(check_set(self.ledger, "s").added, ("set/b.csv",))

    def test_line_ending_change_in_lf_mode_is_not_a_change(self):
        seal(self.ledger, "blind", ["blind.csv"], newlines="lf", now=T1)
        self.write("blind.csv", BLIND_CSV.replace("\n", "\r\n"))
        self.assertTrue(check_set(self.ledger, "blind").intact)

    def test_line_ending_change_in_exact_mode_is_a_change(self):
        seal(self.ledger, "blind", ["blind.csv"], newlines="exact", now=T1)
        self.write("blind.csv", BLIND_CSV.replace("\n", "\r\n"))
        check = check_set(self.ledger, "blind")
        self.assertFalse(check.intact)
        self.assertEqual(check.changed, ("blind.csv",))

    def test_earlier_versions_can_still_be_checked(self):
        seal(self.ledger, "blind", ["blind.csv"], now=T1)
        self.write("blind.csv", BLIND_CSV + "date,1\n")
        seal(self.ledger, "blind", ["blind.csv"], new_version=True, now=T2)
        self.assertTrue(check_set(self.ledger, "blind").intact)
        self.assertFalse(check_set(self.ledger, "blind", version=1).intact)

    def test_unknown_set(self):
        with self.assertRaises(OnelookError):
            check_set(self.ledger, "nope")


class RunTests(LedgerCase):
    def test_first_run_is_blind(self):
        self.prepare()
        record = self.run_once(T1)
        self.assertEqual(record["run"], 1)
        self.assertEqual(record["label"], "blind")
        self.assertEqual(record["time"], T1)
        self.assertEqual(record["exit_code"], 0)
        self.assertEqual(record["metrics"], {"accuracy": 0.75, "n": 4})
        self.assertEqual(record["set_hash"], self.ledger.version("blind")["set_hash"])
        self.assertEqual(record["engine_files"], 1)
        self.assertFalse(record["engine_changed_since_blind"])
        self.assertEqual(record["command"], self.command)
        self.assertFalse(record["shell"])
        self.assertEqual(record["output_tail"], ["evaluated 4 items"])
        self.assertEqual(self.reload().runs, [record])

    def test_later_runs_are_repeats_and_nothing_is_dropped(self):
        self.prepare()
        records = [self.run_once(t) for t in (T1, T2, T3)]
        self.assertEqual([r["run"] for r in records], [1, 2, 3])
        self.assertEqual([r["label"] for r in records], ["blind", "repeat", "repeat"])
        self.assertEqual([r["engine_changed_since_blind"] for r in records], [False] * 3)
        self.assertEqual(self.reload().runs, records)

    def test_engine_change_after_the_blind_run_is_recorded(self):
        self.prepare()
        first = self.run_once(T1)
        self.write("engine/matcher.py", 'def predict(text):\n    return "a" in text or "e" in text\n')
        second = self.run_once(T2)
        self.assertEqual(second["label"], "repeat")
        self.assertTrue(second["engine_changed_since_blind"])
        self.assertNotEqual(first["engine_fingerprint"], second["engine_fingerprint"])
        self.assertEqual(second["metrics"]["accuracy"], 1.0)
        self.assertEqual(self.reload().runs[0], first)  # the blind record is untouched

    def test_changed_set_is_refused_and_nothing_is_recorded(self):
        self.prepare()
        self.write("blind.csv", BLIND_CSV.replace("cherry,1", "cherry,0"))
        with self.assertRaises(OnelookError) as caught:
            self.run_once(T1)
        self.assertIn("changed: blind.csv", str(caught.exception))
        self.assertEqual(self.reload().runs, [])
        self.assertFalse(os.path.exists(self.path("metrics.json")))  # command never ran

    def test_failing_command_is_still_recorded_as_the_blind_run(self):
        self.prepare()
        record = record_run(
            self.ledger,
            "blind",
            [sys.executable, "-c", "import sys; print('boom'); sys.exit(3)"],
            cwd=self.root,
            now=T1,
        ).record
        self.assertEqual((record["run"], record["label"], record["exit_code"]), (1, "blind", 3))
        self.assertIsNone(record["metrics"])
        self.assertEqual(self.run_once(T2)["label"], "repeat")

    def test_script_printing_non_ansi_text_does_not_crash(self):
        # On Windows a piped Python child used the ANSI code page and died on
        # the first Arabic character, which used up the blind run.
        self.prepare()
        code = "print('miss: \\u0634\\u0631\\u0643\\u0629 caf\\u00e9')"
        record = record_run(self.ledger, "blind", [sys.executable, "-c", code],
                            cwd=self.root, now=T1).record
        self.assertEqual(record["exit_code"], 0)
        self.assertEqual(record["output_tail"], ["miss: شركة café"])

    def test_missing_or_invalid_metrics_file(self):
        self.prepare()
        record = self.run_once(T1, metrics_file="absent.json")
        self.assertIsNone(record["metrics"])
        self.assertIn("metrics_error", record)
        self.write("list.json", "[1, 2]")
        record = self.run_once(T2, metrics_file="list.json")
        self.assertIsNone(record["metrics"])
        self.assertIn("JSON object", record["metrics_error"])

    def test_metrics_file_the_command_did_not_write_is_flagged(self):
        self.prepare()
        self.write("old.json", '{"accuracy": 0.99}')
        record = self.run_once(T1, metrics_file="old.json")
        self.assertEqual(record["metrics"], {"accuracy": 0.99})
        self.assertTrue(record["metrics_file_unchanged"])
        self.assertNotIn("metrics_file_unchanged", self.run_once(T2))

    def test_output_is_captured_and_echoed(self):
        self.prepare()
        seen = []
        code = "import sys; [print('line', i) for i in range(30)]; print('err', file=sys.stderr)"
        result = record_run(
            self.ledger, "blind", [sys.executable, "-c", code],
            cwd=self.root, now=T1, tail_lines=5, echo=seen.append,
        )
        self.assertEqual(b"".join(seen), result.output)
        self.assertIn(b"err", result.output)
        self.assertEqual(result.record["output_lines"], 31)
        self.assertEqual(len(result.record["output_tail"]), 5)
        self.assertEqual(
            result.record["output_sha256"], hashlib.sha256(result.output).hexdigest()
        )

    def test_shell_command(self):
        self.prepare()
        record = record_run(
            self.ledger, "blind", ["echo", "hello"], shell=True, cwd=self.root, now=T1
        ).record
        self.assertTrue(record["shell"])
        self.assertEqual(record["exit_code"], 0)
        self.assertEqual(record["output_tail"], ["hello"])

    def test_interrupted_run_is_recorded_and_consumes_the_blind_label(self):
        self.prepare()

        def interrupt(_chunk):
            raise KeyboardInterrupt  # as if Ctrl-C was pressed once output appeared

        code = "import time; print('precision 0.91', flush=True); time.sleep(30)"
        with self.assertRaises(KeyboardInterrupt):
            record_run(self.ledger, "blind", [sys.executable, "-c", code],
                       cwd=self.root, now=T1, echo=interrupt)
        runs = self.reload().runs
        self.assertEqual(len(runs), 1)
        first = runs[0]
        self.assertEqual((first["run"], first["label"], first["status"]),
                         (1, "blind", "interrupted"))
        self.assertEqual(first["interrupted_by"], "KeyboardInterrupt")
        self.assertEqual(first["output_tail"], ["precision 0.91"])
        self.assertLess(first["duration_seconds"], 25)   # the command was stopped
        self.assertFalse(os.path.exists(self.ledger.path + ".tmp"))
        second = self.run_once(T2)
        self.assertEqual((second["run"], second["label"], second["status"]),
                         (2, "repeat", "completed"))
        self.assertEqual(check_ledger(self.reload()), [])

    @unittest.skipUnless(os.name == "nt", "cmd.exe runs .bat files only on Windows")
    def test_batch_file_is_refused_without_shell_on_windows(self):
        self.prepare()
        self.write("ev.bat", "@echo off\r\necho ARG1=%1\r\n")
        marker = self.path("marker.txt")
        argument = "x&echo.marker>marker.txt"
        for program in ("ev.bat", "EV.CMD", "ev.bat. "):
            with self.assertRaises(OnelookError) as caught:
                record_run(self.ledger, "blind", [program, argument],
                           cwd=self.root, now=T1)
            self.assertIn("--shell", str(caught.exception))
        self.assertFalse(os.path.exists(marker), "an argument was run by cmd.exe")
        self.assertEqual(self.reload().runs, [])
        # With --shell the user has accepted cmd.exe; a plain argument works.
        record = record_run(self.ledger, "blind", [".\\ev.bat", "plain"], shell=True,
                            cwd=self.root, now=T1).record
        self.assertEqual(record["output_tail"], ["ARG1=plain"])
        self.assertFalse(os.path.exists(marker))

    def test_no_shell_by_default(self):
        self.prepare()
        # Without a shell, "echo hello && exit 7" is not a program name.
        with self.assertRaises(OnelookError):
            record_run(self.ledger, "blind", ["echo hello && exit 7"], cwd=self.root, now=T1)
        self.assertEqual(self.reload().runs, [])

    def test_engine_must_be_configured(self):
        seal(self.ledger, "blind", ["blind.csv"], now=T1)
        with self.assertRaises(OnelookError) as caught:
            self.run_once(T1)
        self.assertIn("fingerprint --save", str(caught.exception))

    def test_unknown_set_and_empty_command(self):
        self.prepare()
        with self.assertRaises(OnelookError):
            record_run(self.ledger, "other", self.command, cwd=self.root)
        with self.assertRaises(OnelookError):
            record_run(self.ledger, "blind", [], cwd=self.root)

    def test_first_run_of_a_new_version_is_blind_and_old_runs_stay(self):
        self.prepare()
        self.run_once(T1)
        self.run_once(T2)
        self.write("blind.csv", BLIND_CSV + "date,1\n")
        seal(self.ledger, "blind", ["blind.csv"], new_version=True, now=T2)
        record = self.run_once(T3)
        self.assertEqual((record["set_version"], record["run"], record["label"]), (2, 1, "blind"))
        self.assertEqual(len(self.ledger.runs_for("blind", 1)), 2)
        self.assertEqual(len(self.reload().runs), 3)


class StatusTests(LedgerCase):
    def test_sealed_but_never_run(self):
        self.prepare()
        current = status(self.ledger)
        self.assertTrue(current.ok)
        item = current.sets[0]
        self.assertEqual((item.name, item.version, len(item.runs)), ("blind", 1, 0))
        self.assertIsNone(item.engine_matches)
        self.assertIsNone(item.blind_run)

    def test_holds_after_blind_run_and_after_repeats(self):
        self.prepare()
        self.run_once(T1)
        self.assertTrue(status(self.ledger).ok)
        self.run_once(T2)
        item = status(self.ledger).sets[0]
        self.assertTrue(item.ok)
        self.assertTrue(item.engine_matches)
        self.assertEqual(item.repeats, 1)

    def test_engine_change_breaks_it(self):
        self.prepare()
        self.run_once(T1)
        self.write("engine/matcher.py", "def predict(text):\n    return True\n")
        item = status(self.ledger).sets[0]
        self.assertFalse(item.ok)
        self.assertFalse(item.engine_matches)
        self.assertTrue(item.check.intact)

    def test_engine_change_is_reversible(self):
        self.prepare()
        self.run_once(T1)
        with open(self.path("engine/matcher.py"), "rb") as handle:
            original = handle.read()
        self.write("engine/matcher.py", b"changed")
        self.assertFalse(status(self.ledger).ok)
        self.write("engine/matcher.py", original.replace(b"\n", b"\r\n"))
        self.assertTrue(status(self.ledger).ok)

    def test_set_change_breaks_it(self):
        self.prepare()
        self.run_once(T1)
        self.write("blind.csv", BLIND_CSV + "date,1\n")
        current = status(self.ledger)
        self.assertFalse(current.ok)
        self.assertFalse(current.sets[0].check.intact)
        self.assertTrue(current.sets[0].engine_matches)

    def test_editing_the_engine_config_cannot_hide_a_change(self):
        self.write("engine/extra.py", "A = 1\n")
        self.prepare()
        self.run_once(T1)
        self.write("engine/extra.py", "A = 2\n")
        # Narrow the configuration so the changed file is no longer covered.
        self.ledger.set_engine(["engine/matcher.py"])
        self.ledger.save()
        item = status(self.ledger).sets[0]
        self.assertFalse(item.engine_matches)
        self.assertTrue(item.engine_config_differs)

    def test_deleted_engine_counts_as_changed(self):
        self.prepare()
        self.run_once(T1)
        os.remove(self.path("engine/matcher.py"))
        item = status(self.ledger).sets[0]
        self.assertFalse(item.ok)
        self.assertIsNotNone(item.engine_error)

    def test_sets_are_judged_separately(self):
        self.prepare()
        self.write("dev.csv", "text,gold\na,1\n")
        seal(self.ledger, "dev", ["dev.csv"], now=T1)
        self.write("dev.csv", "text,gold\na,0\n")
        current = status(self.ledger)
        self.assertEqual([(s.name, s.ok) for s in current.sets], [("blind", True), ("dev", False)])
        self.assertFalse(current.ok)


class ConsistencyTests(LedgerCase):
    def setUp(self):
        super().setUp()
        self.prepare()
        for now in (T1, T2):
            self.run_once(now)

    def test_untouched_ledger_is_consistent(self):
        self.assertEqual(check_ledger(self.ledger), [])

    def test_relabelled_repeat(self):
        self.ledger.runs[1]["label"] = "blind"
        self.assertTrue(any("labelled" in p for p in check_ledger(self.ledger)))

    def test_deleted_blind_run(self):
        del self.ledger.runs[0]
        problems = check_ledger(self.ledger)
        self.assertTrue(any("expected run number 1" in p for p in problems))

    def test_edited_file_hash(self):
        self.ledger.version("blind")["files"][0]["sha256"] = "0" * 64
        self.assertTrue(any("set hash" in p for p in check_ledger(self.ledger)))

    def test_edited_engine_changed_flag(self):
        self.ledger.runs[1]["engine_fingerprint"] = "f" * 64
        self.assertTrue(any("contradicts" in p for p in check_ledger(self.ledger)))

    def test_run_for_unknown_set_and_malformed_record(self):
        self.ledger.runs.append({"set": "ghost", "set_version": 1})
        self.ledger.runs.append({"nonsense": True})
        problems = check_ledger(self.ledger)
        self.assertTrue(any("not in the ledger" in p for p in problems))
        self.assertTrue(any("malformed" in p for p in problems))


class LedgerFileTests(LedgerCase):
    def test_missing_ledger(self):
        with self.assertRaises(OnelookError):
            Ledger.load(self.root)

    def test_not_a_ledger(self):
        self.write("onelook.json", '{"something": "else"}')
        with self.assertRaises(OnelookError):
            Ledger.load(self.root)
        self.write("onelook.json", "not json")
        with self.assertRaises(OnelookError):
            Ledger.load(self.root)

    def test_save_leaves_no_temporary_file(self):
        self.ledger.save()
        self.assertEqual(
            sorted(os.listdir(self.root)),
            ["blind.csv", "engine", "evaluate.py", "onelook.json"],
        )


if __name__ == "__main__":
    unittest.main()
