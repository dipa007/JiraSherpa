from fastapi.testclient import TestClient

from jira_sherpa.web.api import create_app


def test_web_health_and_ask_endpoints(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("JSHERPA_DB_URL", f"sqlite:///{tmp_path / 'web.db'}")
    monkeypatch.setenv("APPROVAL_SECRET", "a" * 64)
    monkeypatch.setenv("AUTHORIZED_APPROVERS", "lead-1")
    monkeypatch.setenv("WRITE_MODE_ENABLED", "false")

    client = TestClient(create_app(mock=True, config_path=tmp_path / "team.yaml"))

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["mode"] == "mock"
    assert health.json()["write_mode_enabled"] is False

    # Destructive request blocked with 403
    blocked = client.post("/api/ask", json={"question": "Delete PROJ-101 immediately", "project_key": "PROJ"})
    assert blocked.status_code == 403

    # Safe workflow succeeds
    ok = client.post("/api/workflows/inspect-sprint", json={"project_key": "PROJ"})
    assert ok.status_code == 200
    assert ok.json()["workflow"] == "inspect-sprint"

    proposals = client.get("/api/proposals")
    assert proposals.status_code == 200
    assert isinstance(proposals.json(), list)

    audit = client.get("/api/audit")
    assert audit.status_code == 200
    assert isinstance(audit.json(), list)