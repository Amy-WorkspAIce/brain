"""Brain learns from apps that serve /api/brain/context: Calendar's meetings, Games' games."""

import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import SECRET, person


class FakeApps:
    def __init__(self):
        self.calendar = {
            "alex": {
                "entries": [
                    {
                        "ref": "e1",
                        "title": "Weekly sync",
                        "kind": "event",
                        "details": "Every Monday 10:00 with Sam Lee and kim.",
                    },
                    {"ref": "e2", "title": "Leak", "kind": "event", "details": "password: hunter2"},
                ],
                "people": [
                    {"ref": "sam", "username": "sam"},
                    {"ref": "kim", "username": "kim"},
                    {"ref": "me", "username": "alex"},
                ],
                "links": [
                    {"from": "self", "to": "e1", "type": "attends"},
                    {"from": "sam", "to": "e1", "type": "attends"},
                    {"from": "self", "to": "sam", "type": "meets_with"},
                    {"from": "me", "to": "kim", "type": "nonsense"},
                    {"from": "self", "to": "missing", "type": "attends"},
                ],
            },
            "sam": {"entries": [], "people": [], "links": []},
        }
        self.games = {
            "alex": {
                "entries": [
                    {
                        "ref": "g1",
                        "title": "Hades",
                        "kind": "thing",
                        "details": "Steam game. 40 h played; playing now.",
                    }
                ],
                "links": [{"from": "self", "to": "g1", "type": "plays"}],
            },
        }
        self.seen: list[tuple[str, str | None]] = []

    def handle(self, req: httpx.Request) -> httpx.Response:
        host = req.url.host
        who = req.headers.get("x-amy-as")
        if host == "directory":
            assert req.url.path == "/api/people"
            return httpx.Response(200, json={"people": {
                "sam": {"username": "sam", "name": "Sam Lee"}}})  # fmt: skip
        assert req.url.path == "/api/brain/context"
        assert req.headers["authorization"] == f"Bearer {host}-key"
        self.seen.append((host, who))
        data = getattr(self, host).get(who)
        return httpx.Response(200, json=data) if data is not None else httpx.Response(404)


@pytest.fixture
def setup(tmp_path):
    fake = FakeApps()
    settings = Settings(
        data_dir=tmp_path,
        api_key="test-key",
        hub_secret=SECRET,
        static_dir=tmp_path / "none",
        calendar_url="http://calendar",
        calendar_key="calendar-key",
        games_url="http://games",
        games_key="games-key",
        directory_url="http://directory",
        directory_key="directory-key",
    )
    app = create_app(
        settings, http=httpx.AsyncClient(transport=httpx.MockTransport(fake.handle)), analyze=False
    )
    with TestClient(app) as c:
        yield c, fake


def mine(client, headers):
    return {
        (e["title"], e["kind"]): e
        for e in client.get("/api/entries", headers=headers, params={"scope": "mine"}).json()
    }


def test_meetings_and_games_land_in_the_persons_own_brain(setup):
    client, fake = setup
    alex = person(client, "alex", "admin")
    sam = person(client, "sam")
    asyncio.run(client.app.state.analyzer.sync_context())
    status = client.app.state.analyzer.status
    assert status["calendar"]["error"] is None and status["games"]["error"] is None
    assert ("calendar", "alex") in fake.seen and ("calendar", "sam") in fake.seen

    a = mine(client, alex)
    assert ("Weekly sync", "event") in a and ("Hades", "thing") in a
    assert ("Sam Lee", "person") in a and ("kim", "person") in a
    assert ("Leak", "event") in a and a[("Leak", "event")]["details"] == ""
    assert a[("Weekly sync", "event")]["created_by"] == "Calendar"
    assert all(e["visibility"] == "private" for e in a.values())
    assert mine(client, sam) == {}

    graph = client.get("/api/graph", headers=alex, params={"scope": "mine"}).json()
    types = sorted(lk["type"] for lk in graph["links"])
    assert types == ["attends", "attends", "meets_with", "plays", "related"]


def test_a_second_pass_replaces_and_respects_learning_off(setup):
    client, fake = setup
    alex = person(client, "alex", "admin")
    asyncio.run(client.app.state.analyzer.sync_context())
    fake.calendar["alex"]["entries"] = []
    fake.games["alex"]["entries"][0]["details"] = "Steam game. Finished."
    asyncio.run(client.app.state.analyzer.sync_context())
    a = mine(client, alex)
    assert ("Weekly sync", "event") not in a
    assert a[("Hades", "thing")]["details"] == "Steam game. Finished."

    client.put("/api/me/settings", headers=alex, json={"auto_analyze": False})
    fake.games["alex"]["entries"][0]["details"] = "Changed again."
    asyncio.run(client.app.state.analyzer.sync_context())
    assert mine(client, alex)[("Hades", "thing")]["details"] == "Steam game. Finished."


def test_an_app_that_is_down_doesnt_stop_the_others(setup):
    client, fake = setup
    alex = person(client, "alex", "admin")
    real = fake.handle

    def flaky(req):
        if req.url.host == "calendar":
            return httpx.Response(500)
        return real(req)

    client.app.state.http._transport = httpx.MockTransport(flaky)
    asyncio.run(client.app.state.analyzer.sync_context())
    status = client.app.state.analyzer.status
    assert status["calendar"]["error"] and status["games"]["error"] is None
    assert ("Hades", "thing") in mine(client, alex)
