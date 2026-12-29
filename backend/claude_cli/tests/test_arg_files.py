"""@file arguments that cannot be read give the CLI's JSON error, not a traceback (#287)."""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import mirofish  # noqa: E402


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = mirofish.main(argv)
    return code, out.getvalue()


class ArgFileErrors(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        cwd = os.getcwd()
        os.chdir(self.d)
        self.addCleanup(os.chdir, cwd)
        with open("a.md", "w", encoding="utf-8") as f:
            f.write("# Seed\n")
        with open("latin1.txt", "wb") as f:
            f.write("Caf\xe9 cr\xe8me".encode("latin-1"))

    def error_of(self, argv):
        code, stdout = run_cli(argv)
        self.assertEqual(code, 1, stdout)
        out = json.loads(stdout)
        self.assertFalse(out["success"])
        return out["error"]

    def test_missing_text_file(self):
        err = self.error_of(["run", "--seed", "a.md", "--requirement", "@missing.txt"])
        self.assertIn("missing.txt", err)
        self.assertIn("not found", err)
        self.assertIn("current folder", err)

    def test_latin1_text_file(self):
        err = self.error_of(["run", "--seed", "a.md", "--requirement", "@latin1.txt"])
        self.assertIn("latin1.txt", err)
        self.assertIn("UTF-8", err)

    def test_missing_json_file(self):
        err = self.error_of(["test", "--simulation", "sim_x", "--spec", "@missing.json"])
        self.assertIn("missing.json", err)
        self.assertIn("not found", err)

    def test_latin1_json_file(self):
        err = self.error_of(["test", "--simulation", "sim_x", "--spec", "@latin1.txt"])
        self.assertIn("latin1.txt", err)
        self.assertIn("UTF-8", err)

    def test_readable_file_still_works(self):
        with open("req.txt", "w", encoding="utf-8") as f:
            f.write("  Will they buy?  \n")
        self.assertEqual(mirofish.read_text_arg("@req.txt"), "Will they buy?")
        self.assertEqual(mirofish.read_text_arg("inline"), "inline")


if __name__ == "__main__":
    unittest.main()
