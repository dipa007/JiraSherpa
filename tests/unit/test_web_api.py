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

def test_strict_llm_key_check_project_switch_and_reset(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("JSHERPA_IGNORE_DOTENV", "1")
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    client = TestClient(create_app(mock=False))

    # 1. Missing LLM key must fail cleanly (no silent fallback)
    bad_ping = client.post(
        "/api/setup/test-llm",
        json={"llm_provider": "deepseek", "llm_api_key": ""},
    )
    assert bad_ping.status_code == 400
    assert "No API key" in bad_ping.json()["detail"] or "Enter an API key" in bad_ping.json()["detail"]

    # 2. Save config with DeepSeek key, then ensure Groq cannot reuse DeepSeek's key
    saved = client.post(
        "/api/setup/save",
        json={
            "jira_site_url": "https://acme.atlassian.net",
            "jira_username": "lead@acme.com",
            "jira_api_token": "ATATT-test-1234",
            "default_project": "ALPHA",
            "llm_provider": "deepseek",
            "llm_api_key": "sk-deepseek-9999",
            "write_mode_enabled": False,
            "sync_team": False,
        },
    )
    assert saved.status_code == 200

    cross_provider = client.post(
        "/api/setup/test-llm",
        json={"llm_provider": "groq", "llm_api_key": ""},
    )
    assert cross_provider.status_code == 400
    assert "belongs to 'deepseek'" in cross_provider.json()["detail"]

    # 3. Switch project and verify known_projects tracks both
    switched = client.post("/api/projects/switch", json={"project_key": "BETA", "sync_team": False})
    assert switched.status_code == 200
    assert switched.json()["current"] == "BETA"
    assert set(switched.json()["projects"]) == {"ALPHA", "BETA"}

    # 4. Reset clears config & secrets cleanly
    reset = client.post("/api/setup/reset", json={"include_db": True, "delete_local_dotenv": False})
    assert reset.status_code == 200
    status_after = client.get("/api/setup/status").json()
    assert status_after["configured"] is False
    assert status_after["llm_key_set"] is False