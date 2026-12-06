"""start_server.sh keeps the previous server log when it starts again."""

import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "start_server.sh")
PORT = "5977"


@unittest.skipIf(os.name == "nt", "start_server.sh is a bash script (runs in WSL / Linux)")
class StartServerLogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        # A Windows autocrlf checkout puts CRLF line endings in the script, which bash cannot run:
        # run an LF copy from the same folder (so the script's own paths still resolve).
        with open(SCRIPT, "rb") as f:
            text = f.read().replace(b"\r\n", b"\n")
        self.script = os.path.join(os.path.dirname(SCRIPT), ".start_server_lf_test.sh")
        with open(self.script, "wb") as f:
            f.write(text)
        self.log = os.path.join(self.tmp, "server.out")
        # A fake `uv` that exits at once: the backend never becomes healthy, so the script stops after startup.
        self.bin = os.path.join(self.tmp, "bin")
        os.mkdir(self.bin)
        fake = os.path.join(self.bin, "uv")
        with open(fake, "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(fake, 0o755)
        self.pidfile = os.path.join(os.path.dirname(HERE), "..", "logs", f"server-{PORT}.pid")
        self.pidfile = os.path.normpath(self.pidfile)

    def tearDown(self):
        for path in (self.pidfile, self.script):
            if os.path.exists(path):
                os.remove(path)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def start(self):
        env = dict(os.environ)
        env.update({"PATH": self.bin + os.pathsep + env.get("PATH", ""), "MIROFISH_LOG": self.log,
                    "MIROFISH_HEALTH_TIMEOUT": "1", "MIROFISH_UPLOAD_DIR": os.path.join(self.tmp, "uploads")})
        subprocess.run(["bash", self.script, "--port", PORT], env=env, capture_output=True, text=True, timeout=60)

    def read(self, path):
        with open(path) as f:
            return f.read()

    def test_previous_log_survives_a_restart(self):
        with open(self.log, "w") as f:
            f.write("crash one\n")
        self.start()
        kept = self.log + ".1"
        self.assertTrue(os.path.exists(kept), "previous log was not kept")
        self.assertEqual(self.read(kept), "crash one\n")
        with open(self.log, "w") as f:
            f.write("crash two\n")
        self.start()
        self.assertEqual(self.read(kept), "crash two\n")
        self.assertEqual(self.read(self.log + ".2"), "crash one\n")

    def test_old_logs_are_capped(self):
        with open(self.log + ".5", "w") as f:
            f.write("oldest\n")
        with open(self.log, "w") as f:
            f.write("latest\n")
        self.start()
        self.assertFalse(os.path.exists(self.log + ".6"))
        self.assertEqual(self.read(self.log + ".1"), "latest\n")
        self.assertFalse(os.path.exists(self.log + ".5"), "oldest log was not dropped")


if __name__ == "__main__":
    unittest.main()
