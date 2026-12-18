"""Brain learns projects and who works on what from Tasks, per person who can see them."""

import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import SECRET, person

STATUSES = [
    {"id": "todo", "name": "To do", "category": "todo"},
    {"id": "doing", "name": "In progress", "category": "doing"},
    {"id": "done", "name": "Done", "category": "done"},
]


def task(key, title, assignee="", status="todo", type_="task", parent=None, due=None):
    return {
        "id": key.lower(),
        "key": key,
        "title": title,
        "assignee": assignee,
        "status": status,
        "type": type_,
        "parent_id": parent,
        "due": due,
        "done_at": None,
        "deleted_at": None,
    }  # noqa: E501


class FakeTasks:
    def __init__(self):
        self.projects = {
            "WEB": {
                "name": "Website relaunch",
                "owner": "alex",
                "shares": [{"username": "sam", "role": "editor"}],
                "description": "New public site.",
            },
            "OPS": {"name": "Server ops", "owner": "kim", "shares": [], "description": ""},
            "HB": {
                "name": "Handbook",
                "owner": "alex",
                "shares": [{"username": "*", "role": "viewer"}],
                "description": "How we work.",
            },
        }
        self.tasks = {
            "WEB": [
                task("WEB-1", "Design", type_="epic"),
                task("WEB-2", "Mockups", "sam", "doing", parent="web-1"),
                task("WEB-3", "Copy", "kim", due="2027-01-10"),
                task("WEB-4", "Old", "sam", "done"),
            ],
            "OPS": [task("OPS-1", "Patch servers", "kim")],
            "HB": [],
        }

    def handle(self, req: httpx.Request) -> httpx.Response:
        assert req.headers["authorization"] == "Bearer tk"
        path = req.url.path
        if path == "/api/users":
            return httpx.Response(
                200, json=[{"username": "sam", "name": "Sam Lee"}, {"username": "kim"}]
            )
        if path == "/api/projects":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": k.lower(),
                        "key": k,
                        "name": p["name"],
                        "owner": p["owner"],
                        "description": p["description"],
                        "statuses": STATUSES,
                        "archived_at": None,
                    }
                    for k, p in self.projects.items()
                ],
            )
        if path.startswith("/api/shares/project/"):
            p = self.projects[path.rsplit("/", 1)[1]]
            return httpx.Response(200, json={"owner": p["owner"], "shares": p["shares"]})
        if path == "/api/tasks":
            return httpx.Response(200, json=self.tasks[req.url.params["project"]])
        return httpx.Response(404, json={"items": []})


@pytest.fixture
def setup(tmp_path):
    fake = FakeTasks()
    settings = Settings(
        data_dir=tmp_path,
        api_key="test-key",
        hub_secret=SECRET,
        static_dir=tmp_path / "none",
        tasks_url="http://tasks",
        tasks_key="tk",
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


def test_each_person_gets_the_projects_they_can_see(setup):
    client, _ = setup
    alex = person(client, "alex", "admin")
    sam = person(client, "sam")
    kim = person(client, "kim")
    status = asyncio.run(client.app.state.analyzer.round())
    assert status["tasks"]["error"] is None

    s = mine(client, sam)
    assert set(s) == {
        ("Website relaunch", "project"),
        ("Design", "project"),
        ("Sam Lee", "person"),
        ("kim", "person"),
    }
    assert "WEB-2 Mockups [In progress]" in s[("Sam Lee", "person")]["details"]
    assert "WEB-4" not in s[("Sam Lee", "person")]["details"]
    assert "1 in progress" in s[("Website relaunch", "project")]["details"]
    assert all(e["visibility"] == "private" and e["created_by"] == "Tasks" for e in s.values())

    k = mine(client, kim)
    assert set(k) == {("Server ops", "project"), ("kim", "person")}
    assert "WEB-3" not in k[("kim", "person")]["details"]

    a = mine(client, alex)
    assert ("Website relaunch", "project") in a and ("Server ops", "project") not in a

    shared = client.get("/api/entries", headers=kim, params={"scope": "shared"}).json()
    assert [(e["title"], e["visibility"]) for e in shared] == [("Handbook", "public")]

    graph = client.get("/api/graph", headers=sam, params={"scope": "mine"}).json()
    types = sorted(lk["type"] for lk in graph["links"])
    assert types == ["part_of", "works_on", "works_on"]


def test_second_pass_replaces_instead_of_piling_up(setup):
    client, fake = setup
    sam = person(client, "sam")
    person(client, "alex", "admin")
    own = client.post(
        "/api/entries",
        headers=sam,
        json={"title": "Design", "kind": "project", "details": "My notes"},
    ).json()
    asyncio.run(client.app.state.analyzer.round())
    assert mine(client, sam)[("Design", "project")]["details"] == "My notes"
    fake.tasks["WEB"] = [task("WEB-2", "Mockups", "sam", "done")]
    asyncio.run(client.app.state.analyzer.round())
    s = mine(client, sam)
    assert set(s) == {("Website relaunch", "project"), ("Design", "project")}
    assert s[("Design", "project")]["id"] == own["id"]
    assert "0 open" in s[("Website relaunch", "project")]["details"]
    assert client.get("/api/graph", headers=sam).json()["links"] == []
    log = client.get("/api/activity", headers=sam).json()
    assert log[0]["action"] == "synced" and "removed" in log[0]["summary"]
    assert client.post(f"/api/activity/{log[0]['id']}/undo", headers=sam).status_code == 400


def test_learning_off_leaves_a_brain_alone(setup):
    client, _ = setup
    sam = person(client, "sam")
    client.put("/api/me/settings", headers=sam, json={"auto_analyze": False})
    asyncio.run(client.app.state.analyzer.round())
    assert mine(client, sam) == {}
