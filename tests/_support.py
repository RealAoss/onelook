"""Shared helpers for the tests.

Importing this module puts ``src`` on ``sys.path`` so the tests run from a
plain checkout. Every test works inside a ``tempfile.TemporaryDirectory``;
nothing is written to the project folder.
"""

import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

BLIND_CSV = "text,gold\nabc,1\nxyz,0\nbanana,1\ncherry,1\n"

MATCHER = 'def predict(text):\n    return "a" in text\n'

# Reads blind.csv, scores it with engine/matcher.py, writes metrics.json.
EVALUATE = """\
import json
import sys

sys.path.insert(0, "engine")
from matcher import predict

with open("blind.csv", encoding="utf-8") as handle:
    rows = [line.strip().split(",") for line in handle if line.strip()][1:]
correct = sum(predict(text) == (gold == "1") for text, gold in rows)
with open("metrics.json", "w", encoding="utf-8") as handle:
    json.dump({"accuracy": correct / len(rows), "n": len(rows)}, handle)
print("evaluated", len(rows), "items")
"""


def write(root, relative, data):
    """Write text (LF line endings, UTF-8) or bytes to ``root/relative``."""
    path = os.path.join(root, *relative.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if isinstance(data, str):
        data = data.encode("utf-8")
    with open(path, "wb") as handle:
        handle.write(data)
    return path


def child_env():
    env = dict(os.environ)
    env["PYTHONPATH"] = SRC + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def run_cli(cwd, *args):
    """Run ``python -m onelook`` in ``cwd``; stdout and stderr are merged."""
    return subprocess.run(
        [sys.executable, "-m", "onelook", *args],
        cwd=cwd,
        env=child_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
    )


class ProjectCase(unittest.TestCase):
    """A temporary project: blind.csv, engine/matcher.py and evaluate.py."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = temporary.name
        write(self.root, "blind.csv", BLIND_CSV)
        write(self.root, "engine/matcher.py", MATCHER)
        write(self.root, "evaluate.py", EVALUATE)
        self.command = [sys.executable, "evaluate.py"]

    def write(self, relative, data):
        return write(self.root, relative, data)

    def path(self, relative):
        return os.path.join(self.root, *relative.split("/"))
