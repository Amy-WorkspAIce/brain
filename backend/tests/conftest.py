import time

import pytest
from amy_common.identity import sign_token
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

AUTH = {"Authorization": "Bearer test-key"}
SECRET = "hub-secret"


@pytest.fixture
def client(tmp_path):
    settings = Settings(
        data_dir=tmp_path, api_key="test-key", hub_secret=SECRET, static_dir=tmp_path / "no-static"
    )
    with TestClient(create_app(settings, analyze=False)) as c:
        yield c


def person(client, name: str, role: str = "member") -> dict:
    """A signed-in session for an account (the first admin becomes the install's owner)."""
    claims = {
        "name": name,
        "role": role,
        "aud": "brain",
        "jti": f"{name}-{time.time()}",
        "exp": time.time() + 60,
    }
    r = client.post("/api/auth/hub", json={"token": sign_token(SECRET, claims)})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['session']}"}


def access(name: str, role: str = "member") -> dict:
    """A hub access token, as the AI Platform sends when Amy works for someone."""
    now = int(time.time())
    claims = {
        "kind": "access",
        "name": name,
        "role": role,
        "aud": "brain",
        "iat": now,
        "exp": now + 300,
    }
    return {"Authorization": f"Bearer {sign_token(SECRET, claims)}"}


class Mcp:
    def __init__(self, client: TestClient, headers: dict):
        self.client = client
        self.headers = headers

    def call(self, tool: str, **arguments) -> tuple[str, bool]:
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        }
        resp = self.client.post("/mcp", json=body, headers=self.headers)
        assert resp.status_code == 200, resp.text
        result = resp.json()["result"]
        return result["content"][0]["text"], result["isError"]
