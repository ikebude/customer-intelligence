import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture
def make_client(monkeypatch, tmp_path):
    """Factory: make_client(**env) -> a TestClient with its own databases and data folder."""
    from fastapi.testclient import TestClient

    from custintel import api, auth, security

    clients = []

    def _make(**env):
        monkeypatch.setenv("CONTROL_DB_PATH", str(tmp_path / "control.db"))
        monkeypatch.setenv("CUSTINTEL_DATA_DIR", str(tmp_path / "workspaces"))
        monkeypatch.delenv("CUSTINTEL_SMTP_HOST", raising=False)
        monkeypatch.delenv("CUSTINTEL_ADMIN_EMAILS", raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, str(v))
        auth.reset_control_planes()
        security.limiter.reset()
        c = TestClient(api.app)
        c.__enter__()
        clients.append(c)
        return c

    yield _make
    for c in clients:
        c.__exit__(None, None, None)
