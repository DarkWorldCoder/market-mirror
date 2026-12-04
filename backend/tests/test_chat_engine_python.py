"""The in-app agent's tools run mm.sh; a checkout without backend/.venv must use the server's own Python."""
import os
import subprocess
import sys
from pathlib import Path

from app.services.chat_agent import bridge

MM = Path(bridge.REPO) / "plugin" / "skills" / "market-mirror" / "scripts" / "mm.sh"


def _engine(tmp_path):
    cli = tmp_path / "backend" / "claude_cli"
    cli.mkdir(parents=True)
    (cli / "mirofish.py").write_text("import sys\nprint('cli ok', *sys.argv[1:])\n")
    return tmp_path


def test_engine_python_uses_the_server_interpreter_when_no_venv(tmp_path, monkeypatch):
    # setenv first so teardown restores the unset state even though engine_python() writes os.environ itself
    monkeypatch.setenv("MARKET_MIRROR_PYTHON", "")
    monkeypatch.delenv("MARKET_MIRROR_PYTHON")
    monkeypatch.setattr(bridge, "engine_home", lambda: str(tmp_path))
    assert bridge.engine_python() == sys.executable
    assert os.environ["MARKET_MIRROR_PYTHON"] == sys.executable


def test_engine_python_leaves_a_real_venv_alone(tmp_path, monkeypatch):
    # setenv first so teardown restores the unset state even though engine_python() writes os.environ itself
    monkeypatch.setenv("MARKET_MIRROR_PYTHON", "")
    monkeypatch.delenv("MARKET_MIRROR_PYTHON")
    venv = tmp_path / "backend" / ".venv" / "bin"
    venv.mkdir(parents=True)
    (venv / "python").write_text("#!/bin/sh\n")
    (venv / "python").chmod(0o755)
    monkeypatch.setattr(bridge, "engine_home", lambda: str(tmp_path))
    assert bridge.engine_python() is None
    assert "MARKET_MIRROR_PYTHON" not in os.environ


def test_engine_python_keeps_an_explicit_choice(monkeypatch):
    monkeypatch.setenv("MARKET_MIRROR_PYTHON", "/opt/custom/python")
    assert bridge.engine_python() == "/opt/custom/python"


def test_mm_sh_cli_runs_with_market_mirror_python(tmp_path):
    home = _engine(tmp_path)
    env = {**os.environ, "MARKET_MIRROR_HOME": str(home), "MARKET_MIRROR_PYTHON": sys.executable}
    out = subprocess.run(["bash", str(MM), "cli", "health"], env=env, capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert "cli ok health" in out.stdout
    env.pop("MARKET_MIRROR_PYTHON")
    out = subprocess.run(["bash", str(MM), "cli", "health"], env=env, capture_output=True, text=True, timeout=30)
    assert out.returncode != 0 and "not set up yet" in out.stderr

