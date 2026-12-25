"""`mirofish.py --version` prints the backend version and exits 0."""

import contextlib
import io
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import mirofish  # noqa: E402


class VersionFlagTests(unittest.TestCase):
    def test_version_flag_prints_non_empty_version_and_exits_0(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                mirofish.main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertTrue(out.getvalue().strip(), "version output is empty")


if __name__ == "__main__":
    unittest.main()
