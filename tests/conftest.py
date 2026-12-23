import pytest


@pytest.fixture(autouse=True)
def isolate_user_home(tmp_path, monkeypatch):
    monkeypatch.setenv("JSHERPA_HOME", str(tmp_path / ".jira-sherpa"))
    monkeypatch.setenv("JSHERPA_DISABLE_KEYRING", "1")