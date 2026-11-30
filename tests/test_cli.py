"""End-to-end tests: ``python -m onelook`` in a temporary project."""

import json
import os
import sys
import unittest

from _support import BLIND_CSV, ProjectCase, run_cli

BETTER_MATCHER = 'def predict(text):\n    return "a" in text or "e" in text\n'


class CliCase(ProjectCase):
    def cli(self, *args, expect=0):
        result = run_cli(self.root, *args)
        self.assertEqual(result.returncode, expect, result.stdout)
        return result.stdout

    def ledger(self):
        with open(self.path("onelook.json"), encoding="utf-8") as handle:
            return json.load(handle)

    def prepare(self):
        self.cli("seal", "blind", "blind.csv", "--note", "written by a colleague")
        self.cli("fingerprint", "engine", "--save")

    def evaluate(self, expect=0):
        return self.cli(
            "run", "blind", "--metrics", "metrics.json", "--", sys.executable, "evaluate.py",
            expect=expect,
        )


class EndToEndTests(CliCase):
    def test_the_whole_protocol(self):
        out = self.cli("seal", "blind", "blind.csv", "--note", "written by a colleague")
        self.assertIn("sealed 'blind' version 1: 1 file, 4 items", out)
        out = self.cli("fingerprint", "engine", "--save")
        fingerprint = out.splitlines()[0]
        self.assertRegex(fingerprint, r"^[0-9a-f]{64}$")
        self.assertIn("saved as the engine in onelook.json", out)
        self.assertEqual(self.cli("fingerprint").splitlines()[0], fingerprint)

        out = self.cli("status")
        self.assertIn("ok    blind (v1): sealed files intact; no runs", out)

        out = self.evaluate()
        self.assertIn("evaluated 4 items", out)
        self.assertIn("recorded run 1 of set 'blind' (version 1) as the blind run", out)
        self.assertIn(f"engine {fingerprint}, exit code 0", out)

        data = self.ledger()
        self.assertEqual(len(data["runs"]), 1)
        run = data["runs"][0]
        self.assertEqual(run["label"], "blind")
        self.assertEqual(run["metrics"], {"accuracy": 0.75, "n": 4})
        self.assertEqual(run["engine_fingerprint"], fingerprint)
        self.assertEqual(data["sets"]["blind"]["versions"][0]["note"], "written by a colleague")

        out = self.cli("status")
        self.assertIn("1 run (blind); engine matches the blind run", out)
        self.assertIn("verified", self.cli("verify"))

        report = self.cli("report")
        self.assertIn("that run is the blind run", report)
        self.assertIn("| 1 | blind |", report)
        with open(self.path("README.md"), "w", encoding="utf-8") as handle:
            handle.write("# Demo\n\n" + report)
        out = self.cli("verify")
        self.assertIn("verified: the README's report is accurate for this checkout", out)

        # Tune the engine after looking, then measure again.
        self.write("engine/matcher.py", BETTER_MATCHER)
        out = self.cli("status", expect=1)
        self.assertIn("FAIL  blind (v1)", out)
        self.assertIn("engine CHANGED since the blind run", out)
        self.assertIn("NOT verified", self.cli("verify", expect=1))

        out = self.evaluate()
        self.assertIn("as a repeat; it is not blind", out)
        self.assertIn("the engine has changed since the blind run", out)
        data = self.ledger()
        self.assertEqual([r["label"] for r in data["runs"]], ["blind", "repeat"])
        self.assertEqual(data["runs"][0], run)
        self.assertTrue(data["runs"][1]["engine_changed_since_blind"])

        report = self.cli("report")
        self.assertIn("run 2 of the same set, a repeat, and is not blind: accuracy 1, n 4", report)
        self.assertIn("the first-run numbers were accuracy 0.75, n 4", report)

        # An up-to-date README verifies again; the code still does not match.
        self.cli("report", "--write", "README.md")
        self.assertIn("verified", self.cli("verify"))
        self.cli("status", expect=1)

    def test_report_json(self):
        self.prepare()
        self.evaluate()
        data = json.loads(self.cli("report", "--format", "json"))
        self.assertEqual(data["onelook"], 1)
        facts = data["sets"][0]
        self.assertEqual(facts["run_count"], 1)
        self.assertEqual(facts["blind_run"]["metrics"]["accuracy"], 0.75)
        self.assertTrue(facts["holds"])


class SealCliTests(CliCase):
    def test_reseal_rules(self):
        self.cli("seal", "blind", "blind.csv")
        self.assertIn("nothing recorded", self.cli("seal", "blind", "blind.csv"))
        self.write("blind.csv", BLIND_CSV + "date,1\n")
        out = self.cli("seal", "blind", "blind.csv", expect=2)
        self.assertIn("onelook: error:", out)
        self.assertIn("--new-version", out)
        out = self.cli("seal", "blind", "blind.csv", "--new-version")
        self.assertIn("sealed 'blind' version 2: 1 file, 5 items", out)
        self.assertEqual(len(self.ledger()["sets"]["blind"]["versions"]), 2)

    def test_exact_mode_and_line_endings(self):
        self.write("strict.csv", BLIND_CSV)
        self.cli("seal", "loose", "blind.csv")
        self.cli("seal", "strict", "strict.csv", "--exact")
        self.write("blind.csv", BLIND_CSV.replace("\n", "\r\n"))
        self.write("strict.csv", BLIND_CSV.replace("\n", "\r\n"))
        out = self.cli("status", expect=1)
        self.assertIn("ok    loose (v1): sealed files intact", out)
        self.assertIn("FAIL  strict (v1): sealed files CHANGED (changed: strict.csv)", out)
        self.assertIn("1 of 2 sets no longer holds", out)

    def test_glob_argument_is_expanded_by_onelook(self):
        self.write("data/a.jsonl", '{"gold": 1}\n')
        self.write("data/b.jsonl", '{"gold": 0}\n{"gold": 1}\n')
        out = self.cli("seal", "many", "data/*.jsonl")
        self.assertIn("2 files, 3 items", out)

    def test_other_ledger_location(self):
        self.write("sub/blind.csv", BLIND_CSV)
        self.cli("seal", "blind", "sub/blind.csv", "--ledger", "sub/onelook.json")
        with open(self.path("sub/onelook.json"), encoding="utf-8") as handle:
            files = json.load(handle)["sets"]["blind"]["versions"][0]["files"]
        self.assertEqual(files[0]["path"], "blind.csv")
        self.assertFalse(os.path.exists(self.path("onelook.json")))


class RunCliTests(CliCase):
    def test_changed_set_is_refused(self):
        self.prepare()
        self.write("blind.csv", BLIND_CSV + "date,1\n")
        out = self.evaluate(expect=2)
        self.assertIn("refusing to run", out)
        self.assertEqual(self.ledger()["runs"], [])

    def test_exit_code_of_the_command_is_passed_on(self):
        self.prepare()
        out = self.cli(
            "run", "blind", "--", sys.executable, "-c", "import sys; sys.exit(5)", expect=5
        )
        self.assertIn("as the blind run", out)
        self.assertEqual(self.ledger()["runs"][0]["exit_code"], 5)
        out = self.cli("status")
        self.assertIn("blind run exited with code 5", out)
        self.cli("status", "--strict", expect=1)

    def test_missing_metrics_file_is_a_failure(self):
        self.prepare()
        out = self.cli(
            "run", "blind", "--metrics", "absent.json", "--", sys.executable, "-c", "pass",
            expect=1,
        )
        self.assertIn("no metrics recorded", out)
        self.assertEqual(len(self.ledger()["runs"]), 1)

    def test_shell_flag(self):
        self.prepare()
        out = self.cli("run", "blind", "--shell", "--", "echo", "from-shell")
        self.assertIn("from-shell", out)
        self.assertTrue(self.ledger()["runs"][0]["shell"])

    def test_tail_zero_keeps_no_output(self):
        self.prepare()
        self.cli("run", "blind", "--tail", "0", "--", sys.executable, "evaluate.py")
        run = self.ledger()["runs"][0]
        self.assertEqual(run["output_tail"], [])
        self.assertEqual(run["output_lines"], 1)

    def test_usage_errors(self):
        self.prepare()
        self.assertIn("after '--'", self.cli("run", "blind", expect=2))
        self.assertIn("no sealed set named 'other'", self.cli(
            "run", "other", "--", sys.executable, "-c", "pass", expect=2))
        self.cli("status", "--", "x", expect=2)

    def test_strict_status_fails_on_repeats(self):
        self.prepare()
        self.evaluate()
        self.cli("status", "--strict")
        self.evaluate()
        out = self.cli("status")
        self.assertIn("2 runs (1 blind, 1 repeat)", out)
        self.cli("status", "--strict", expect=1)


class OtherCliTests(CliCase):
    def test_redirected_output_is_utf8_without_help_from_the_environment(self):
        # Without PYTHONIOENCODING a redirected stream on Windows uses the
        # ANSI code page; `onelook report > report.md` crashed on Arabic.
        import subprocess
        from _support import child_env
        env = child_env()
        env.pop("PYTHONIOENCODING", None)
        env.pop("PYTHONUTF8", None)
        note = "كتبه زميل"
        for args in (("seal", "blind", "blind.csv", "--note", note), ("report",)):
            result = subprocess.run([sys.executable, "-m", "onelook", *args], cwd=self.root,
                                    env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn(note, result.stdout.decode("utf-8"))

    def test_commands_need_a_ledger(self):
        for command in ("status", "report", "verify", "fingerprint"):
            with self.subTest(command):
                self.assertIn("no ledger at", self.cli(command, expect=2))
        self.assertFalse(os.path.exists(self.path("onelook.json")))

    def test_fingerprint_without_save_writes_nothing(self):
        out = self.cli("fingerprint", "engine", "--list")
        self.assertIn("1 file; include: engine; ignore: .git, __pycache__, *.pyc; newlines: lf", out)
        self.assertIn("  engine/matcher.py", out)
        self.assertFalse(os.path.exists(self.path("onelook.json")))

    def test_fingerprint_ignore_and_separators(self):
        self.write("engine/cache/blob.bin", b"\x00")
        with_cache = self.cli("fingerprint", "engine").splitlines()[0]
        without = self.cli("fingerprint", "engine", "--ignore", "cache").splitlines()[0]
        self.assertNotEqual(with_cache, without)
        backslash = self.cli("fingerprint", "engine\\", "--ignore", "cache").splitlines()[0]
        if os.name == "nt":
            self.assertEqual(backslash, without)
        self.cli("fingerprint", "engine", "--ignore", "cache", "--save")
        self.assertEqual(
            self.ledger()["engine"],
            {
                "include": ["engine"],
                "ignore": [".git", "__pycache__", "*.pyc", "cache"],
                "newlines": "lf",
            },
        )
        self.assertEqual(self.cli("fingerprint").splitlines()[0], without)

    def test_status_with_no_sets(self):
        self.cli("fingerprint", "engine", "--save")
        self.assertIn("no sealed sets", self.cli("status"))

    def test_verify_named_readme(self):
        self.prepare()
        self.evaluate()
        self.write("RESULTS.md", "nothing here\n")
        out = self.cli("verify", "--readme", "RESULTS.md", expect=1)
        self.assertIn("no onelook report block found", out)
        self.cli("report", "--write", "RESULTS.md")
        self.cli("verify", "--readme", "RESULTS.md")

    def test_version(self):
        self.assertRegex(self.cli("--version"), r"^onelook \d+\.\d+\.\d+")


if __name__ == "__main__":
    unittest.main()
