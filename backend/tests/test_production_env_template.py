"""Keep the production environment example aligned with its startup checks."""
import importlib.util
import os
import re
import unittest
from pathlib import Path
from unittest.mock import patch

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / ".env.production.example"


class ProductionTemplateTests(unittest.TestCase):
    def test_template_documents_settings(self):
        text = EXAMPLE.read_text(encoding="utf-8")
        names = set(re.findall(r"^(?:#\s*)?([A-Z][A-Z0-9_]+)=", text, re.M))
        expected = {"MM_ACCOUNTS", "MM_PUBLIC_ORIGIN", "MM_SIGNUPS", "MM_DATABASE_URL",
                    "MM_MAX_SPEND_USD", "MM_JOB_DB_PATH", "MM_JOB_WORKERS",
                    "MM_JOB_EXTERNAL_WORKERS", "MM_JOB_LIMIT_PROVIDER", "MM_JOB_LIMIT_WORKSPACE",
                    "MM_JOB_LIMIT_LANE", "MM_JOB_MAX_ATTEMPTS", "MM_JOB_LEASE_S", "MM_JOB_STOP_GRACE"}
        self.assertFalse(expected - names, f"Missing settings: {expected - names}")
        for doc in ("docs/ACCOUNTS.md", "docs/JOBS.md", "README.md"):
            self.assertIn(doc, text)
            self.assertTrue((ROOT / doc).is_file())

    def test_placeholder_secrets_must_be_replaced_and_team_origin_is_required(self):
        values = {k: v for k, v in dotenv_values(EXAMPLE).items() if v is not None}
        self.assertEqual(values["MM_ACCOUNTS"], "off")
        self.assertEqual(values["MM_SIGNUPS"], "invite")
        self.assertNotIn("MM_MAX_SPEND_USD", values)
        # Import the actual config module in an isolated environment without app startup,
        # then exercise the same production guard that the server calls.
        spec = importlib.util.spec_from_file_location("production_template_config", ROOT / "backend/app/config.py")
        module = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, values, clear=True):
            os.environ["MIROFISH_ENV_FILE"] = str(EXAMPLE)
            spec.loader.exec_module(module)
            errors = module.Config.production_errors()
            self.assertTrue(any("SECRET_KEY" in error for error in errors))
            self.assertTrue(any("MM_API_AUTH_TOKEN" in error for error in errors))
            os.environ.update(SECRET_KEY="a" * 64, MM_API_AUTH_TOKEN="b" * 64)
            self.assertEqual(module.Config.production_errors(), [])
            os.environ["MM_ACCOUNTS"] = "on"
            self.assertTrue(any("MM_PUBLIC_ORIGIN" in error for error in module.Config.production_errors()))
            os.environ["MM_PUBLIC_ORIGIN"] = "https://team.example.org"
            self.assertEqual(module.Config.production_errors(), [])
