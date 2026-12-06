"""A value set in the real environment must win over the same key in .env (#830).

The test loads backend/app/config.py by path in a child process. It does not import the app
package, so Flask is not needed. It uses python-dotenv when it is installed; otherwise a
stand-in with the same override rule is used, so the test also runs in a bare environment.
"""

import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
CONFIG = BACKEND / "app" / "config.py"
ROOT_ENV = BACKEND.parent / ".env"

CHILD = textwrap.dedent("""
    import importlib.util
    import os
    import sys
    import types

    try:
        import dotenv  # noqa: F401
    except ImportError:
        def load_dotenv(path=None, override=False):
            if path is None:
                return False
            with open(path, encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, value = line.split("=", 1)
                    key = key.strip()
                    if override or key not in os.environ:
                        os.environ[key] = value.strip()
            return True

        stub = types.ModuleType("dotenv")
        stub.load_dotenv = load_dotenv
        sys.modules["dotenv"] = stub

    spec = importlib.util.spec_from_file_location("config_under_test", sys.argv[1])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    print("PORT=" + os.environ.get("FLASK_PORT", ""))
    print("KEY=" + os.environ.get("MM_TEST_KEY", ""))
    print("ONLY=" + os.environ.get("MM_TEST_ONLY_IN_FILE", ""))
""")


def _run_child(env):
    return subprocess.run([sys.executable, "-c", CHILD, str(CONFIG)], env=env, cwd=str(BACKEND),
                          capture_output=True, text=True, timeout=120)


class EnvFilePrecedenceTest(unittest.TestCase):
    def _env_with_file(self, tmp, text, **exported):
        env_file = Path(tmp) / ".env"
        env_file.write_text(text, encoding="utf-8")
        env = {k: v for k, v in os.environ.items()
               if k not in ("FLASK_PORT", "MM_TEST_KEY", "MM_TEST_ONLY_IN_FILE")}
        env.update(MIROFISH_ENV_FILE=str(env_file), **exported)
        return env

    def test_exported_value_beats_env_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_with_file(tmp, "FLASK_PORT=5001\nMM_TEST_KEY=from_file\n",
                                      FLASK_PORT="5011", MM_TEST_KEY="from_env")
            out = _run_child(env)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("PORT=5011", out.stdout)
            self.assertIn("KEY=from_env", out.stdout)

    def test_env_file_still_fills_keys_that_are_not_exported(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._env_with_file(tmp, "MM_TEST_ONLY_IN_FILE=from_file\n")
            out = _run_child(env)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("ONLY=from_file", out.stdout)

    def test_exported_value_wins_when_no_env_file_is_found(self):
        # No MIROFISH_ENV_FILE and no repo-root .env: config takes its no-file branch.
        if ROOT_ENV.exists():
            self.skipTest("a repo-root .env exists; the no-file branch is not reached")
        env = {k: v for k, v in os.environ.items() if k != "MIROFISH_ENV_FILE"}
        env.update(FLASK_PORT="5011")
        out = _run_child(env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("PORT=5011", out.stdout)


if __name__ == "__main__":
    unittest.main()
