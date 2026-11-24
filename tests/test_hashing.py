import hashlib
import os
import tempfile
import unittest

from _support import write

from onelook import OnelookError
from onelook.hashing import Pattern, combine, expand, fingerprint, hash_bytes, hash_file


class HashFileTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = temporary.name

    def test_lf_mode_hashes_crlf_as_lf(self):
        unix = write(self.root, "unix.txt", b"one\ntwo\n")
        windows = write(self.root, "windows.txt", b"one\r\ntwo\r\n")
        expected = hashlib.sha256(b"one\ntwo\n").hexdigest()
        self.assertEqual(hash_file(unix, "lf"), (expected, 8))
        self.assertEqual(hash_file(windows, "lf"), (expected, 8))

    def test_exact_mode_hashes_the_bytes_as_they_are(self):
        windows = write(self.root, "windows.txt", b"one\r\ntwo\r\n")
        expected = hashlib.sha256(b"one\r\ntwo\r\n").hexdigest()
        self.assertEqual(hash_file(windows, "exact"), (expected, 10))
        self.assertNotEqual(hash_file(windows, "exact")[0], hash_file(windows, "lf")[0])

    def test_lone_carriage_return_is_not_normalised(self):
        path = write(self.root, "old-mac.txt", b"one\rtwo\r")
        self.assertEqual(hash_file(path, "lf")[0], hashlib.sha256(b"one\rtwo\r").hexdigest())

    def test_crlf_split_across_read_chunks(self):
        # The CR is the last byte of the first 64 KiB chunk, the LF the
        # first byte of the second.
        data = b"a" * 65535 + b"\r\n" + b"b" * 10 + b"\r"
        path = write(self.root, "big.bin", data)
        self.assertEqual(hash_file(path, "lf"), hash_bytes(data, "lf"))
        self.assertEqual(hash_file(path, "lf")[1], len(data) - 1)
        self.assertEqual(hash_file(path, "exact"), hash_bytes(data, "exact"))

    def test_unknown_mode_and_missing_file(self):
        path = write(self.root, "a.txt", b"a")
        with self.assertRaises(OnelookError):
            hash_file(path, "crlf")
        with self.assertRaises(OnelookError):
            hash_file(os.path.join(self.root, "absent.txt"))


class CombineTests(unittest.TestCase):
    def test_matches_the_documented_definition(self):
        a = hashlib.sha256(b"A").hexdigest()
        b = hashlib.sha256(b"B").hexdigest()
        by_hand = hashlib.sha256(
            b"onelook-fingerprint-v1\n"
            + b"src/a.py\0" + a.encode() + b"\n"
            + b"src/b.py\0" + b.encode() + b"\n"
        ).hexdigest()
        self.assertEqual(combine([("src/a.py", a), ("src/b.py", b)]), by_hand)

    def test_order_of_input_does_not_matter(self):
        entries = [("b", "2" * 64), ("a", "1" * 64), ("a/b", "3" * 64)]
        self.assertEqual(combine(entries), combine(reversed(entries)))

    def test_path_and_content_both_count(self):
        base = combine([("a", "1" * 64)])
        self.assertNotEqual(base, combine([("b", "1" * 64)]))
        self.assertNotEqual(base, combine([("a", "2" * 64)]))
        self.assertNotEqual(base, combine([]))


class PatternTests(unittest.TestCase):
    def check(self, pattern, path, expected, floating=False):
        self.assertEqual(
            Pattern(pattern, floating=floating).matches(path),
            expected,
            f"{pattern!r} vs {path!r}",
        )

    def test_include_patterns(self):
        for pattern, path, expected in [
            ("src", "src/a.py", True),
            ("src", "src/deep/a.py", True),
            ("src", "lib/src/a.py", False),
            ("src/", "src/a.py", True),
            ("./src", "src/a.py", True),
            ("src\\pkg", "src/pkg/a.py", True),
            ("*.py", "a.py", True),
            ("*.py", "src/a.py", False),
            ("src/*.py", "src/a.py", True),
            ("src/*.py", "src/deep/a.py", False),
            ("src/**/*.py", "src/a.py", True),
            ("src/**/*.py", "src/deep/er/a.py", True),
            ("src/**/*.py", "src/a.txt", False),
            ("**/*.py", "a.py", True),
            ("src/**", "src/a/b", True),
            ("a?.py", "ab.py", True),
            ("a?.py", "a/.py", False),
            ("[ab].py", "a.py", True),
            ("[!ab].py", "a.py", False),
            ("[!ab].py", "c.py", True),
            ("x[[]1].py", "x[1].py", True),
            ("SRC", "src/a.py", False),
            ("", "anything/at/all", True),
        ]:
            self.check(pattern, path, expected)

    def test_ignore_patterns_without_slash_apply_at_any_depth(self):
        self.check("__pycache__", "src/__pycache__/a.pyc", True, floating=True)
        self.check("*.pyc", "src/deep/a.pyc", True, floating=True)
        self.check("*.pyc", "src/deep/a.py", False, floating=True)
        self.check("build/tmp", "src/build/tmp/x", False, floating=True)
        self.check("build/tmp", "build/tmp/x", True, floating=True)

    def test_parent_references_are_rejected(self):
        with self.assertRaises(OnelookError):
            Pattern("../other")


def make_tree(root, newline=b"\n"):
    write(root, "src/a.py", b"x = 1" + newline + b"y = 2" + newline)
    write(root, "src/pkg/b.py", b"z = 3" + newline)
    write(root, "README.md", b"hello" + newline)


class FingerprintTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.one = os.path.join(temporary.name, "one")
        self.two = os.path.join(temporary.name, "two")
        make_tree(self.one)

    def test_paths_are_recorded_with_forward_slashes(self):
        result = fingerprint(self.one, ["src"])
        self.assertEqual([p for p, _ in result.files], ["src/a.py", "src/pkg/b.py"])
        self.assertEqual(result.hash, combine(result.files))

    def test_same_tree_with_crlf_has_the_same_fingerprint(self):
        make_tree(self.two, newline=b"\r\n")
        self.assertEqual(fingerprint(self.one, ["src"]).hash, fingerprint(self.two, ["src"]).hash)

    def test_exact_mode_sees_the_line_ending_difference(self):
        make_tree(self.two, newline=b"\r\n")
        self.assertNotEqual(
            fingerprint(self.one, ["src"], newlines="exact").hash,
            fingerprint(self.two, ["src"], newlines="exact").hash,
        )

    def test_backslash_and_slash_patterns_are_equivalent(self):
        self.assertEqual(
            fingerprint(self.one, ["src\\pkg\\*.py"]).hash,
            fingerprint(self.one, ["src/pkg/*.py"]).hash,
        )
        self.assertEqual(
            fingerprint(self.one, ["src\\"]).hash, fingerprint(self.one, ["./src/**"]).hash
        )

    def test_independent_of_where_the_tree_lives(self):
        make_tree(self.two)
        self.assertEqual(fingerprint(self.one, ["."]).hash, fingerprint(self.two, [""]).hash)

    def test_sensitive_to_content_change(self):
        before = fingerprint(self.one, ["src"]).hash
        write(self.one, "src/a.py", b"x = 1\ny = 3\n")
        self.assertNotEqual(before, fingerprint(self.one, ["src"]).hash)

    def test_sensitive_to_added_file(self):
        before = fingerprint(self.one, ["src"]).hash
        write(self.one, "src/c.py", b"")
        self.assertNotEqual(before, fingerprint(self.one, ["src"]).hash)

    def test_sensitive_to_removed_file(self):
        before = fingerprint(self.one, ["src"]).hash
        os.remove(os.path.join(self.one, "src", "pkg", "b.py"))
        self.assertNotEqual(before, fingerprint(self.one, ["src"]).hash)

    def test_sensitive_to_rename(self):
        before = fingerprint(self.one, ["src"]).hash
        os.replace(os.path.join(self.one, "src", "a.py"), os.path.join(self.one, "src", "c.py"))
        self.assertNotEqual(before, fingerprint(self.one, ["src"]).hash)

    def test_sensitive_to_moving_content_between_files(self):
        write(self.two, "src/a.py", b"ab")
        write(self.two, "src/b.py", b"")
        before = fingerprint(self.two, ["src"]).hash
        write(self.two, "src/a.py", b"a")
        write(self.two, "src/b.py", b"b")
        self.assertNotEqual(before, fingerprint(self.two, ["src"]).hash)

    def test_files_outside_the_patterns_do_not_count(self):
        before = fingerprint(self.one, ["src"]).hash
        write(self.one, "README.md", b"changed\n")
        write(self.one, "notes/todo.txt", b"new\n")
        self.assertEqual(before, fingerprint(self.one, ["src"]).hash)

    def test_default_ignores_and_exclude(self):
        before = fingerprint(self.one, ["."], exclude=("onelook.json",))
        write(self.one, "src/__pycache__/a.cpython-314.pyc", b"\0")
        write(self.one, "src/pkg/stale.pyc", b"\0")
        write(self.one, ".git/HEAD", b"ref\n")
        write(self.one, "onelook.json", b"{}")
        after = fingerprint(self.one, ["."], exclude=("onelook.json",))
        self.assertEqual(before.hash, after.hash)
        self.assertEqual(
            [p for p, _ in after.files], ["README.md", "src/a.py", "src/pkg/b.py"]
        )

    def test_custom_ignore(self):
        paths = expand(self.one, ["."], ignore=["src/pkg", "*.md"])
        self.assertEqual(paths, ["src/a.py"])

    def test_matching_is_case_sensitive_everywhere(self):
        with self.assertRaises(OnelookError):
            fingerprint(self.one, ["SRC"])

    def test_no_matching_file_is_an_error(self):
        with self.assertRaises(OnelookError):
            fingerprint(self.one, ["nothing-here"])


if __name__ == "__main__":
    unittest.main()
