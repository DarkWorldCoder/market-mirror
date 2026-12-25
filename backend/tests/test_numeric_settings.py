"""A numeric setting that does not parse names the variable instead of raising from deep inside the import."""
import json
import os
import subprocess
import sys

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _run(code, **env):
    full = {k: v for k, v in os.environ.items() if not k.startswith(("MEMORY_", "COGNEE_", "LOCAL_GRAPH_", "OASIS_", "REPORT_AGENT_", "FLASK_"))}
    full.update(env, MIROFISH_ENV_FILE=os.devnull, PYTHONPATH=BACKEND)
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=BACKEND, env=full, timeout=120)


def test_a_bad_float_names_the_variable_and_the_import_still_works():
    out = _run("from app.config import Config; import json; print(json.dumps([Config.MEMORY_MIN_SIMILARITY, Config.setting_errors()]))",
               MEMORY_MIN_SIMILARITY="0,3")
    assert out.returncode == 0, out.stderr
    value, errors = json.loads(out.stdout.strip().splitlines()[-1])
    assert value == 0.3
    assert len(errors) == 1 and "MEMORY_MIN_SIMILARITY" in errors[0] and "'0,3'" in errors[0]


def test_a_bad_int_names_the_variable_and_validate_reports_it():
    out = _run("from app.config import Config; import json; print(json.dumps([Config.COGNEE_INGEST_BATCH, Config.validate()]))",
               COGNEE_INGEST_BATCH="twenty")
    assert out.returncode == 0, out.stderr
    value, errors = json.loads(out.stdout.strip().splitlines()[-1])
    assert value == 20
    assert [e for e in errors if "COGNEE_INGEST_BATCH" in e and "'twenty'" in e]


def test_good_and_blank_values_report_nothing():
    out = _run("from app.config import Config; import json; print(json.dumps([Config.OASIS_DEFAULT_MAX_ROUNDS, Config.REPORT_AGENT_TEMPERATURE, Config.setting_errors()]))",
               OASIS_DEFAULT_MAX_ROUNDS=" 12 ", REPORT_AGENT_TEMPERATURE="")
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout.strip().splitlines()[-1]) == [12, 0.5, []]


def test_a_bad_flask_port_is_reported_by_startup_errors():
    out = _run("import run, json; print(json.dumps(run._port_errors()))", FLASK_PORT="80a")
    assert out.returncode == 0, out.stderr
    errors = json.loads(out.stdout.strip().splitlines()[-1])
    assert len(errors) == 1 and "FLASK_PORT" in errors[0] and "'80a'" in errors[0]


def test_startup_exits_with_code_1_and_no_traceback_on_a_bad_setting():
    out = _run("import sys, run; sys.argv = ['run.py']; run.main()", MEMORY_ENTITY_SIMILARITY="high", MM_LOCAL_APP="1")
    assert out.returncode == 1
    assert "MEMORY_ENTITY_SIMILARITY" in out.stdout and "'high'" in out.stdout
    assert "Traceback" not in out.stderr


def test_a_blank_flask_port_means_the_default_in_the_check_and_in_startup():
    out = _run("import run, json; print(json.dumps([run._port_errors(), run._flask_port()]))", FLASK_PORT="  ")
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout.strip().splitlines()[-1]) == [[], 5001]
    out = _run("import run, json; print(json.dumps([run._port_errors(), run._flask_port()]))", FLASK_PORT=" 8080 ")
    assert json.loads(out.stdout.strip().splitlines()[-1]) == [[], 8080]


def test_the_job_worker_exits_with_code_1_on_a_bad_setting():
    out = _run("from app.jobs import worker; import sys; sys.exit(worker.main([]))", COGNEE_INGEST_BATCH="twenty")
    assert out.returncode == 1
    assert "COGNEE_INGEST_BATCH" in out.stderr and "'twenty'" in out.stderr
    assert "Traceback" not in out.stderr
