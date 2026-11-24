"""Run the examples in README.md.

Between ``<!-- walkthrough:begin -->`` and ``<!-- walkthrough:end -->`` the
README is treated as a script:

* a fenced block preceded by ``<!-- file: NAME -->`` is written to NAME;
* in a ``console`` block, each line starting with ``$ onelook`` is run and
  the lines after it must be the command's output (dates aside);
* ``<!-- exit: N -->`` before a console block gives the expected exit
  status of its commands (default 0).

Python blocks containing ``>>>`` are run as doctests, in a directory that
holds the walkthrough's files as first written.
"""

import doctest
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from _support import ROOT, child_env, write

from onelook import hashing
from onelook.cli import build_parser

README = os.path.join(ROOT, "README.md")
BLOCK = re.compile(
    r"(?:<!-- (?P<key>file|exit): (?P<value>\S+) -->\n)?"
    r"```(?P<language>[a-z]*)\n(?P<body>.*?)\n```",
    re.S,
)
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def read_readme():
    with open(README, encoding="utf-8") as handle:
        return handle.read().replace("\r\n", "\n")


def walkthrough(text):
    start = text.index("<!-- walkthrough:begin -->")
    end = text.index("<!-- walkthrough:end -->")
    return [m.groupdict() for m in BLOCK.finditer(text, start, end)]


def normalise(text):
    lines = [line.rstrip() for line in DATE.sub("DATE", text).strip().splitlines()]
    return "\n".join(lines)


def split_console(body):
    """Yield (command line, expected output) pairs from a console block."""
    command, output = None, []
    for line in body.split("\n"):
        if line.startswith("$ "):
            if command is not None:
                yield command, "\n".join(output)
            command, output = line[2:], []
        else:
            output.append(line)
    if command is not None:
        yield command, "\n".join(output)


def to_argv(command):
    words = shlex.split(command)
    assert words[0] == "onelook", command
    rest = [sys.executable if word == "python" else word for word in words[1:]]
    return [sys.executable, "-m", "onelook", *rest]


class WalkthroughTests(unittest.TestCase):
    maxDiff = None

    def test_walkthrough_runs_as_written(self):
        blocks = walkthrough(read_readme())
        commands = 0
        with tempfile.TemporaryDirectory() as root:
            for block in blocks:
                if block["key"] == "file":
                    write(root, block["value"], block["body"] + "\n")
                elif block["language"] == "console":
                    expected_status = int(block["value"]) if block["key"] == "exit" else 0
                    for command, expected in split_console(block["body"]):
                        commands += 1
                        result = subprocess.run(
                            to_argv(command),
                            cwd=root,
                            env=child_env(),
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            text=True,
                            encoding="utf-8",
                        )
                        with self.subTest(command=command):
                            self.assertEqual(result.returncode, expected_status, result.stdout)
                            self.assertEqual(
                                normalise(result.stdout), normalise(expected), command
                            )
        self.assertGreaterEqual(commands, 8)

    def test_python_examples(self):
        text = read_readme()
        examples = [
            m.group("body")
            for m in BLOCK.finditer(text)
            if m.group("language") == "python" and ">>> " in m.group("body")
        ]
        self.assertGreaterEqual(len(examples), 2)
        files = {}
        for block in walkthrough(text):
            if block["key"] == "file":
                files.setdefault(block["value"], block["body"] + "\n")
        parser = doctest.DocTestParser()
        runner = doctest.DocTestRunner(verbose=False, optionflags=doctest.ELLIPSIS)
        here = os.getcwd()
        with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, child_env()):
            for name, body in files.items():
                write(root, name, body)
            os.chdir(root)
            try:
                for number, example in enumerate(examples, start=1):
                    test = parser.get_doctest(
                        example, {}, f"README example {number}", README, 0
                    )
                    runner.run(test)
            finally:
                os.chdir(here)
        self.assertEqual(runner.failures, 0, "a README doctest failed; see output above")
        self.assertGreaterEqual(runner.tries, 10)


class ReadmeFactsTests(unittest.TestCase):
    def setUp(self):
        self.text = read_readme()

    def test_install_line(self):
        self.assertIn("pip install git+https://github.com/RealAoss/onelook", self.text)

    def test_every_command_and_option_is_documented(self):
        parser = build_parser()
        subparsers = next(
            a for a in parser._actions if a.__class__.__name__ == "_SubParsersAction"
        )
        for name, sub in subparsers.choices.items():
            self.assertIn(f"onelook {name}", self.text)
            for action in sub._actions:
                for option in action.option_strings:
                    if option.startswith("--") and option != "--help":
                        self.assertIn(option, self.text, f"{name} {option}")

    def test_hashing_definition_matches_the_code(self):
        self.assertIn(hashing.FINGERPRINT_HEADER.decode().strip(), self.text)
        for pattern in hashing.DEFAULT_IGNORE:
            self.assertIn(f"`{pattern}`", self.text)


if __name__ == "__main__":
    unittest.main()
