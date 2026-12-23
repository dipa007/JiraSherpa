from fastapi.testclient import TestClient

from jira_sherpa.web.api import create_app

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

    blocked = client.post("/api/ask", json={"question": "Delete PROJ-101 immediately", "project_key": "PROJ"})
    assert blocked.status_code == 403

    ok = client.post("/api/workflows/inspect-sprint", json={"project_key": "PROJ"})
    assert ok.status_code == 200
    assert ok.json()["workflow"] == "inspect-sprint"

    assert client.get("/api/proposals").status_code == 200
    assert client.get("/api/audit").status_code == 200


def test_setup_wizard_team_editor_and_session_guard(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    token = "local-test-secret-token"
    client = TestClient(create_app(mock=True, auth_token=token))

    # Unauthenticated API call must fail with 401
    assert client.get("/api/setup/status").status_code == 401

    # Opening /?token=... sets HttpOnly cookie and redirects to /
    boot = client.get(f"/?token={token}", follow_redirects=False)
    assert boot.status_code == 302
    assert "jsherpa_session" in boot.cookies

    # Subsequent calls succeed with session cookie
    status = client.get("/api/setup/status")
    assert status.status_code == 200

    saved = client.post(
        "/api/setup/save",
        json={
            "jira_site_url": "https://acme.atlassian.net",
            "jira_username": "lead@acme.com",
            "jira_api_token": "ATATT-demo-token",
            "default_project": "PROJ",
            "llm_provider": "mock",
            "write_mode_enabled": False,
            "sync_team": True,
        },
    )
    assert saved.status_code == 200
    assert saved.json()["synced_members"] >= 1

    # Team policy can be fetched and updated via API
    team = client.get("/api/team?project_key=PROJ")
    assert team.status_code == 200
    policy = team.json()["policy"]
    policy["members"][0]["wip_limit"] = 5

    updated = client.post("/api/team", json={"project_key": "PROJ", "policy": policy})
    assert updated.status_code == 200
    assert client.get("/api/team?project_key=PROJ").json()["policy"]["members"][0]["wip_limit"] == 5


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