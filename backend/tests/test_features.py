"""Brain 0.3: facts follow their files (AMY-149), merging (AMY-150), privacy over an account's
life (AMY-153), search by meaning (AMY-141), Home search (AMY-142) and questions that fit a
chat (AMY-152)."""

import asyncio
import json
import time

import httpx
import pytest
from amy_common.identity import sign_token
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import SECRET, person

CONCEPTS = [
    {"design", "designs", "designer", "look", "looks", "visual"},
    {"budget", "cost", "money", "spend"},
    {"garden", "plants", "vegetables"},
]


def fake_vector(text: str) -> list[float]:
    said = {w.strip(".,()?!").lower() for w in text.split()}
    return [float(len(said & c)) for c in CONCEPTS] + [0.01]


class World:
    """Docs (with files that can disappear) and an AI Platform with an embedding model."""

    def __init__(self):
        self.files = {"d1": "Sam Lee leads the website relaunch. " * 3}
        self.embeddings = True

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/api/files/") and path.endswith("/text"):
            item = path.split("/")[3]
            if item not in self.files:
                return httpx.Response(404, json={"detail": "No such file"})
            return httpx.Response(200, json={"id": item, "name": item, "text": self.files[item]})
        if path == "/api/files":
            return httpx.Response(200, json={"app": "Docs", "items": [], "folders": []})
        if path == "/v1/embeddings":
            if not self.embeddings:
                return httpx.Response(404, json={"detail": "No embedding model"})
            texts = json.loads(request.content)["input"]
            data = [{"index": i, "embedding": fake_vector(t)} for i, t in enumerate(texts)]
            return httpx.Response(200, json={"model": "fake-embed", "data": data})
        return httpx.Response(404)


@pytest.fixture
def world():
    return World()


@pytest.fixture
def client(tmp_path, world):
    settings = Settings(
        data_dir=tmp_path,
        api_key="test-key",
        hub_secret=SECRET,
        static_dir=tmp_path / "none",
        ai_url="http://ai",
        ai_key="k",
        docs_url="http://docs",
        docs_key="dk",
    )
    http = httpx.AsyncClient(transport=httpx.MockTransport(world))
    with TestClient(create_app(settings, http=http, analyze=False)) as c:
        yield c


SOURCE = {"app": "docs", "id": "d1", "label": "Relaunch plan", "open": "/d/d1"}


def read(client, owner: str, found: dict) -> int:
    found = {"entries": [], "links": [], "questions": []} | found
    return client.app.state.analyzer.apply(owner, found, SOURCE)


def entry(client, headers, title: str) -> dict:
    hit = [e for e in client.get("/api/entries", headers=headers).json() if e["title"] == title]
    return client.get(f"/api/entries/{hit[0]['id']}", headers=headers).json() if hit else {}


def test_a_file_read_again_replaces_what_it_said(client):
    sam = person(client, "sam")
    client.post("/api/entries", headers=sam, json={"title": "Sam Lee", "kind": "person"})
    read(client, "sam", {
        "entries": [{"title": "Website relaunch", "kind": "project", "details": "Due in March."},
                    {"title": "Sam Lee", "kind": "person", "details": "Leads the relaunch."}],
        "links": [{"from": "Sam Lee", "to": "Website relaunch", "type": "leads"}],
    })  # fmt: skip
    project = entry(client, sam, "Website relaunch")
    assert project["details"] == "Due in March."
    assert project["sources"][0]["label"] == "Relaunch plan" and not project["source_gone"]
    assert len(project["links"]) == 1
    client.patch(f"/api/entries/{project['id']}", headers=sam,
                 json={"details": "Due in March.\n\nBudget is set by Kim."})  # fmt: skip

    read(client, "sam", {
        "entries": [{"title": "Website relaunch", "kind": "project", "details": "Due in April."}],
    })  # fmt: skip
    project = entry(client, sam, "Website relaunch")
    assert project["details"] == "Due in April.\n\nBudget is set by Kim."
    assert project["links"] == []
    assert entry(client, sam, "Sam Lee")["created_by"] == "sam"


def test_a_deleted_file_flags_its_entries(client, world):
    sam = person(client, "sam")
    read(client, "sam", {"entries": [{"title": "Website relaunch", "kind": "project",
                                      "details": "Due in March."}]})  # fmt: skip
    asyncio.run(client.app.state.analyzer.check_gone())
    assert not entry(client, sam, "Website relaunch")["source_gone"]
    del world.files["d1"]
    asyncio.run(client.app.state.analyzer.check_gone())
    project = entry(client, sam, "Website relaunch")
    assert project["source_gone"] and project["sources"][0]["gone"]


def add(client, headers, title, kind="person", details=""):
    body = {"title": title, "kind": kind, "details": details}
    return client.post("/api/entries", headers=headers, json=body).json()


def test_merging_moves_links_and_questions_and_undoes(client):
    sam = person(client, "sam")
    short, full = add(client, sam, "Sam", details="Likes tea."), add(client, sam, "Sam Lee")
    project = add(client, sam, "Relaunch", "project")
    client.post(
        "/api/links", headers=sam, json={"from": short["id"], "to": project["id"], "type": "leads"}
    )
    client.post(
        "/api/links", headers=sam, json={"from": short["id"], "to": full["id"], "type": "knows"}
    )
    db = client.app.state.brain.db
    db.insert("questions", {"id": "q1", "owner": "sam", "text": "What is Sam's role?", "topic": "",
                            "about": short["id"], "why": "", "weight": 1, "status": "open",
                            "answer": None, "created_at": time.time(), "closed_at": None})  # fmt: skip

    dupes = client.get("/api/duplicates", headers=sam).json()
    assert [{d["a"]["title"], d["b"]["title"]} for d in dupes] == [{"Sam", "Sam Lee"}]

    kept = client.post(f"/api/entries/{short['id']}/merge", headers=sam, json={"into": full["id"]})
    assert kept.status_code == 200
    kept = kept.json()
    assert "Likes tea." in kept["details"] and "Also called Sam." in kept["details"]
    assert [(lk["type"], lk["other"]["title"]) for lk in kept["links"]] == [("leads", "Relaunch")]
    assert db.one("SELECT about FROM questions WHERE id = 'q1'")["about"] == full["id"]
    assert client.get(f"/api/entries/{short['id']}", headers=sam).status_code == 404
    assert client.get("/api/duplicates", headers=sam).json() == []

    merged = next(
        a for a in client.get("/api/activity", headers=sam).json() if a["action"] == "merged"
    )
    assert client.post(f"/api/activity/{merged['id']}/undo", headers=sam).status_code == 200
    back = client.get(f"/api/entries/{short['id']}", headers=sam).json()
    assert back["details"] == "Likes tea."
    assert sorted(lk["type"] for lk in back["links"]) == ["knows", "leads"]
    assert client.get(f"/api/entries/{full['id']}", headers=sam).json()["details"] == ""
    assert db.one("SELECT about FROM questions WHERE id = 'q1'")["about"] == short["id"]


def test_not_the_same_is_remembered_and_others_cant_merge(client):
    sam, kim = person(client, "sam"), person(client, "kim")
    a, b = add(client, sam, "Alex"), add(client, sam, "Alex Kim")
    assert (
        client.post(
            "/api/duplicates/dismiss", headers=sam, json={"a": a["id"], "b": b["id"]}
        ).status_code
        == 204
    )
    assert client.get("/api/duplicates", headers=sam).json() == []
    assert (
        client.post(
            f"/api/entries/{a['id']}/merge", headers=kim, json={"into": b["id"]}
        ).status_code
        == 404
    )
    mine = add(client, kim, "Alex")
    r = client.post(f"/api/entries/{mine['id']}/merge", headers=kim, json={"into": a["id"]})
    assert r.status_code == 404


def test_forget_everything_about_someone_and_undo(client):
    sam = person(client, "sam")
    kim = add(client, sam, "Kim")
    project = add(client, sam, "Relaunch", "project", "Due in March.\nKim sets the budget.")
    client.post(
        "/api/links", headers=sam, json={"from": kim["id"], "to": project["id"], "type": "works_on"}
    )
    client.app.state.brain.db.insert("questions", {
        "id": "q1", "owner": "sam", "text": "Is Kim still on the team?", "topic": "", "about": None,
        "why": "", "weight": 1, "status": "open", "answer": None, "created_at": time.time(),
        "closed_at": None})  # fmt: skip
    out = client.post(f"/api/entries/{kim['id']}/forget-everything", headers=sam).json()
    assert out == {"forgot": "Kim", "links": 1, "questions": 1, "mentions": 1}
    assert (
        client.get(f"/api/entries/{project['id']}", headers=sam).json()["details"]
        == "Due in March."
    )
    assert client.get("/api/questions", headers=sam).json()["questions"] == []

    act = next(
        a for a in client.get("/api/activity", headers=sam).json() if a["action"] == "forgot_all"
    )
    client.post(f"/api/activity/{act['id']}/undo", headers=sam)
    back = client.get(f"/api/entries/{kim['id']}", headers=sam).json()
    assert back["title"] == "Kim" and len(back["links"]) == 1
    assert (
        "Kim sets the budget."
        in client.get(f"/api/entries/{project['id']}", headers=sam).json()["details"]
    )
    assert len(client.get("/api/questions", headers=sam).json()["questions"]) == 1


def test_download_my_brain_has_only_my_things(client):
    sam, kim = person(client, "sam"), person(client, "kim")
    add(client, sam, "Mine")
    add(client, kim, "Kim's secret")
    r = client.get("/api/me/export", headers=sam)
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    body = r.json()
    assert [e["title"] for e in body["entries"]] == ["Mine"] and body["owner"] == "sam"
    assert "settings" in body and "activity" in body


def test_a_deleted_account_takes_its_brain_with_it(client):
    alex = person(client, "alex", "admin")
    sam = person(client, "sam")
    add(client, sam, "Sam's note")
    add(client, alex, "Alex's note")
    client.post(
        "/api/entries", headers=alex, json={"title": "Office", "kind": "place", "shared": True}
    )
    event = sign_token(SECRET, {"kind": "account-deleted", "name": "sam", "aud": "brain",
                                "jti": "e1", "exp": time.time() + 60})  # fmt: skip
    r = client.post("/api/auth/hub/account-deleted", json={"token": event})
    assert r.status_code == 200
    titles = {e["title"] for e in client.get("/api/entries", headers=alex).json()}
    assert titles == {"Alex's note", "Office"}
    assert client.app.state.brain.db.rows("SELECT * FROM entries WHERE owner = 'sam'") == []
    assert client.get("/api/entries", headers=sam).status_code == 401


def test_search_by_meaning_finds_what_words_miss(client, world):
    sam, kim = person(client, "sam"), person(client, "kim")
    add(client, sam, "Sam Lee", details="Designs the website.")
    add(client, sam, "Budget", "fact", details="Money for the relaunch.")
    add(client, kim, "Kim's designer", details="Designs Kim's visual style.")
    assert asyncio.run(client.app.state.meaning.index()) == 3
    found = client.get("/api/entries", headers=sam, params={"q": "who makes it look good"}).json()
    assert [e["title"] for e in found] == ["Sam Lee"]
    hits = client.get("/api/search", headers=sam, params={"q": "how much can we spend"}).json()
    assert [(h["title"], h["open"].startswith("/e/")) for h in hits] == [("Budget", True)]
    shared = client.get("/api/search/items", headers=sam, params={"q": "how much can we spend"})
    assert [(i["title"], i["kind"]) for i in shared.json()["items"]] == [
        ("Budget", hits[0]["kind"])
    ]
    designs = client.get("/api/search/items", headers=sam, params={"q": "designs"}).json()
    assert [i["title"] for i in designs["items"]] == ["Sam Lee"]

    world.embeddings = False
    client.app.state.meaning.off_until = 0
    assert (
        client.get("/api/entries", headers=sam, params={"q": "who makes it look good"}).json() == []
    )
    assert (
        client.get("/api/search", headers=sam, params={"q": "Sam"}).json()[0]["title"] == "Sam Lee"
    )


def test_a_question_that_fits_comes_back_with_recall_and_can_be_answered(client):
    sam = person(client, "sam")
    brain = client.app.state.brain
    db = brain.db
    db.insert("questions", {"id": "q1", "owner": "sam", "text": "Who designs the new website?",
                            "topic": "relaunch", "about": None, "why": "", "weight": 2,
                            "status": "open", "answer": None, "created_at": time.time(),
                            "closed_at": None})  # fmt: skip
    r = client.post("/api/recall", headers=sam, json={"query": "How is the relaunch going?"}).json()
    assert r["question"] == {
        "id": "q1",
        "text": "Who designs the new website?",
        "topic": "relaunch",
    }
    assert (
        client.post("/api/recall", headers=sam, json={"query": "Lunch plans?"}).json()["question"]
        is None
    )

    learned = client.post("/api/learn", headers=sam,
                          json={"answered": [{"id": "q1", "answer": "Priya does."}]}).json()  # fmt: skip
    assert learned["changes"][0]["action"] == "answered"
    assert db.one("SELECT status FROM questions WHERE id = 'q1'")["status"] == "answered"
    assert (
        client.post("/api/recall", headers=sam, json={"query": "the relaunch"}).json()["question"]
        is None
    )

    client.put("/api/topics/muted", headers=sam, json={"topic": "budget", "muted": True})
    db.insert("questions", {"id": "q2", "owner": "sam", "text": "What is the relaunch budget?",
                            "topic": "budget", "about": None, "why": "", "weight": 1,
                            "status": "open", "answer": None, "created_at": time.time(),
                            "closed_at": None})  # fmt: skip
    assert (
        client.post("/api/recall", headers=sam, json={"query": "relaunch budget"}).json()[
            "question"
        ]
        is None
    )


def test_the_map_shows_my_files_but_not_others(client):
    sam, kim = person(client, "sam"), person(client, "kim")
    read(client, "sam", {"entries": [{"title": "Website relaunch", "kind": "project",
                                      "details": "Due in March.", }]})  # fmt: skip
    project = entry(client, sam, "Website relaunch")
    client.patch(f"/api/entries/{project['id']}", headers=sam, json={"visibility": "public"})
    mine = client.get("/api/graph", headers=sam).json()["sources"]
    assert mine == [{"id": "docs:d1", "app": "docs", "item_id": "d1", "label": "Relaunch plan",
                     "open": "/d/d1", "entries": [project["id"]]}]  # fmt: skip
    theirs = client.get("/api/graph", headers=kim).json()
    assert [e["title"] for e in theirs["entries"]] == ["Website relaunch"] and theirs[
        "sources"
    ] == []
