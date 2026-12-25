"""/api/simulation/history: reports are scanned once per request and the version is the release constant."""

import json

import pytest

from app import create_app
from app.api import simulation as simulation_api
from app.config import Config
from app.services.simulation_manager import SimulationManager, SimulationState
from app.utils.production import VERSION


def _write_report(reports_dir, folder, simulation_id, report_id, created_at):
    path = reports_dir / folder
    path.mkdir(parents=True)
    (path / "meta.json").write_text(
        json.dumps({"simulation_id": simulation_id, "report_id": report_id, "created_at": created_at}),
        encoding="utf-8",
    )


@pytest.fixture
def client(tmp_path, monkeypatch):
    reports_dir = tmp_path / "reports"
    reports_dir.mkdir()
    monkeypatch.setattr(Config, "UPLOAD_FOLDER", str(tmp_path))

    simulations = [
        SimulationState(simulation_id=f"sim_{i}", project_id=f"proj_{i}", graph_id=f"graph_{i}")
        for i in range(5)
    ]
    monkeypatch.setattr(SimulationManager, "list_simulations", lambda self, project_id=None: simulations)
    monkeypatch.setattr(SimulationManager, "get_simulation_config", lambda self, simulation_id: None)
    monkeypatch.setattr(simulation_api.SimulationRunner, "get_run_state", classmethod(lambda cls, sid: None))
    monkeypatch.setattr(simulation_api.ProjectManager, "get_project", classmethod(lambda cls, pid: None))

    app = create_app()
    app.config.update(TESTING=True)
    return app.test_client(), reports_dir


def test_history_scans_reports_once_and_picks_the_latest_per_simulation(client, monkeypatch):
    http, reports_dir = client
    # Many reports: two per simulation for sim_0 to sim_3, none for sim_4.
    for i in range(4):
        _write_report(reports_dir, f"old_{i}", f"sim_{i}", f"report_old_{i}", "2026-01-01T00:00:00")
        _write_report(reports_dir, f"new_{i}", f"sim_{i}", f"report_new_{i}", "2026-02-01T00:00:00")
    _write_report(reports_dir, "orphan", "sim_gone", "report_orphan", "2026-03-01T00:00:00")

    scans = []
    real_scan = simulation_api._latest_report_ids_by_simulation
    monkeypatch.setattr(
        simulation_api,
        "_latest_report_ids_by_simulation",
        lambda: scans.append(1) or real_scan(),
    )

    response = http.get("/api/simulation/history")

    assert response.status_code == 200
    assert len(scans) == 1
    report_ids = {row["simulation_id"]: row["report_id"] for row in response.json["data"]}
    assert report_ids == {
        "sim_0": "report_new_0",
        "sim_1": "report_new_1",
        "sim_2": "report_new_2",
        "sim_3": "report_new_3",
        "sim_4": None,
    }


def test_history_without_a_reports_folder_returns_no_report_ids(client):
    http, reports_dir = client
    reports_dir.rmdir()

    response = http.get("/api/simulation/history")

    assert response.status_code == 200
    assert [row["report_id"] for row in response.json["data"]] == [None] * 5


def test_history_version_comes_from_the_release_constant(client):
    http, _ = client

    response = http.get("/api/simulation/history")

    assert {row["version"] for row in response.json["data"]} == {f"v{VERSION}"}
