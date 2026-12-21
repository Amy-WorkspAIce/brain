import hashlib

from app.scopes import SCOPES
from tests.conftest import AUTH


def test_every_route_and_tool_has_a_scope(client):
    assert SCOPES.uncovered(client.app) == []
    assert SCOPES.uncovered_tools(client.app.state.mcp.tools) == []


def test_amy_129_a_grant_without_scopes_may_do_nothing(client):
    key = "amy_" + "o" * 40
    body = {"name": "Old", "key_hash": hashlib.sha256(key.encode()).hexdigest(), "grants": {}}
    r = client.put("/api/service-accounts/hub/o1", json=body, headers=AUTH)
    assert any("update the Admin Dashboard" in n for n in r.json()["notes"])
    r = client.get("/api/entries", headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 403 and "AMY-129" in r.json()["detail"]
