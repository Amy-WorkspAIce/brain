"""Brain links people to their Directory contacts and leaves contact details to Directory
(AMY-195)."""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.directory_source import found_details, without_details
from app.main import create_app
from tests.conftest import AUTH, SECRET, access, person


class FakeDirectory:
    """Contacts per Directory user ('' is the main key: the install's owner)."""

    def __init__(self):
        self.books: dict[str, list[dict]] = {
            "": [
                {"id": "c-sam", "name": "Sam Lee", "member": None, "mine": True, "fields": [
                    {"kind": "email", "value": "sam@acme.test", "label": "", "public": False}]},
                {"id": "c-alex", "name": "Alex", "member": "alex", "mine": True, "you": True,
                 "fields": []},
            ],
            "kim": [],
        }  # fmt: skip
        self.public = [
            {"id": "c-alex", "name": "Alex", "member": "alex", "mine": False, "fields": []},
            {"id": "c-kim", "name": "Kim Park", "member": "kim", "mine": False, "fields": [
                {"kind": "email", "value": "kim@acme.test", "label": "", "public": True}]},
        ]  # fmt: skip
        self.calls: list[tuple[str, str, str]] = []

    def handle(self, req: httpx.Request) -> httpx.Response:
        assert req.headers["authorization"] == "Bearer dk"
        who = req.headers.get("x-amy-as", "")
        path = req.url.path
        self.calls.append((req.method, path, who))
        book = self.books.setdefault(who, [])
        if path == "/api/directory":
            return httpx.Response(200, json=self.public)
        if path == "/api/contacts" and req.method == "GET":
            return httpx.Response(200, json=book + [c for c in self.public if c not in book])
        if path == "/api/contacts" and req.method == "POST":
            body = json.loads(req.content)
            c = {"id": f"c-new-{len(book)}", "name": body["name"], "member": None, "mine": True,
                 "fields": [f | {"public": False} for f in body.get("fields", [])],
                 "tags": body.get("tags", [])}  # fmt: skip
            book.append(c)
            return httpx.Response(201, json=c)
        if path.endswith("/link"):
            cid = path.split("/")[3]
            c = next(c for c in book if c["id"] == cid)
            c["linked"] = {"username": json.loads(req.content)["username"]}
            return httpx.Response(200, json=c)
        if path.endswith("/fields"):
            cid = path.split("/")[3]
            c = next(c for c in book if c["id"] == cid)
            c["fields"] += [f | {"public": False} for f in json.loads(req.content)["fields"]]
            return httpx.Response(200, json=c)
        if path.startswith("/api/contacts/") and req.method == "DELETE":
            cid = path.split("/")[3]
            book[:] = [c for c in book if c["id"] != cid]
            return httpx.Response(204)
        if path.endswith("/face/small"):
            return httpx.Response(404, json={})
        if path.endswith("/face"):
            linked = any(c["id"] == path.split("/")[3] and c.get("immich") for c in book)
            return httpx.Response(200, content=b"jpg", headers={"content-type": "image/jpeg"}) \
                if linked else httpx.Response(404, json={})  # fmt: skip
        if path.startswith("/api/contacts/") or path.startswith("/api/directory/"):
            cid = path.split("/")[3]
            pool = self.public if path.startswith("/api/directory/") else book + self.public
            c = next((c for c in pool if c["id"] == cid), None)
            return httpx.Response(200, json=c) if c else httpx.Response(404, json={})
        return httpx.Response(404, json={})


@pytest.fixture
def setup(tmp_path):
    fake = FakeDirectory()
    settings = Settings(
        data_dir=tmp_path, api_key="test-key", hub_secret=SECRET, static_dir=tmp_path / "none",
        directory_url="http://directory", directory_key="dk",
    )  # fmt: skip
    app = create_app(
        settings, http=httpx.AsyncClient(transport=httpx.MockTransport(fake.handle)), analyze=False
    )
    with TestClient(app) as c:
        yield c, fake


def entry(client, headers, title):
    found = [e for e in client.get("/api/entries", headers=headers).json() if e["title"] == title]
    return client.get(f"/api/entries/{found[0]['id']}", headers=headers).json()


def test_details_are_found_and_taken_out():
    text = (
        "Designer at Acme.\nEmail: sam@acme.test\nPhone +1 555 0100 (mobile). Birthday 1990-04-02"
    )
    fields = found_details(text)
    assert {(f["kind"], f["value"]) for f in fields} == {
        ("email", "sam@acme.test"), ("phone", "+1 555 0100"), ("birthday", "1990-04-02"),
    }  # fmt: skip
    assert without_details(text, fields).startswith("Designer at Acme.")
    assert "sam@" not in without_details(text, fields) and "555" not in without_details(
        text, fields
    )
    assert found_details("Started 2024-03-01 with 12 people") == []


def test_people_link_to_their_contacts_and_details_move_to_directory(setup):
    client, fake = setup
    alex = person(client, "alex", "admin")
    sam = client.post(
        "/api/entries",
        json={"title": "Sam Lee", "kind": "person", "details": "Runs design.\nPhone: +1 555 0100"},
        headers=alex,
    ).json()
    client.post("/api/entries", json={"title": "Jo Park", "kind": "person",
                "details": "jo@park.test, met at the fair"}, headers=alex)  # fmt: skip
    status = asyncio.run(client.app.state.analyzer.round())
    assert status["directory"]["error"] is None

    got = client.get(f"/api/entries/{sam['id']}", headers=alex).json()
    assert got["contact"]["contact_id"] == "c-sam"
    assert got["details"] == "Runs design."
    sam_fields = {f["value"] for f in fake.books[""][0]["fields"]}
    assert sam_fields == {"sam@acme.test", "+1 555 0100"}

    jo = entry(client, alex, "Jo Park")
    assert jo["contact"]["name"] == "Jo Park" and jo["details"] == "met at the fair"
    assert any(c["name"] == "Jo Park" for c in fake.books[""])

    you = entry(client, alex, "alex")
    assert you["you"] and you["contact"]["contact_id"] == "c-alex"

    shown = client.get(f"/api/entries/{sam['id']}/contact", headers=alex).json()
    assert shown["contact"]["fields"][0]["value"] == "sam@acme.test"
    assert "photo" not in shown["contact"]
    fake.books[""][0]["immich"] = {"type": "person", "id": "p1", "name": "Sam"}
    shown = client.get(f"/api/entries/{sam['id']}/contact", headers=alex).json()
    assert shown["contact"]["photo"] == "data:image/jpeg;base64,anBn"

    hits = client.get("/api/search/items", params={"q": "sam lee"}, headers=alex).json()["items"]
    [hit] = [h for h in hits if h["id"] == sam["id"]]
    assert hit["image"] == f"/api/entries/{sam['id']}/face/small"
    pic = client.get(hit["image"], headers=alex)
    assert pic.status_code == 200 and pic.content == b"jpg"
    assert pic.headers["content-type"] == "image/jpeg"
    assert ("GET", "/api/contacts/c-sam/face/small", "") in fake.calls
    fake.books[""][0].pop("immich")
    assert client.get(hit["image"], headers=alex).status_code == 404


def test_each_brain_uses_its_own_address_book(setup):
    client, fake = setup
    person(client, "alex", "admin")
    kim = person(client, "kim")
    client.post("/api/entries", json={"title": "Sam Lee", "kind": "person",
                "details": "Neighbour, sam@home.test"}, headers=kim)  # fmt: skip
    asyncio.run(client.app.state.analyzer.round())
    assert ("POST", "/api/contacts", "kim") in fake.calls
    assert [c["name"] for c in fake.books["kim"]] == ["Sam Lee"]
    assert {f["value"] for f in fake.books[""][0]["fields"]} == {"sam@acme.test"}


def test_learning_from_chat_sends_details_to_directory(setup):
    client, fake = setup
    person(client, "alex", "admin")
    r = client.post(
        "/api/learn",
        json={"add": [{"title": "Rae", "kind": "person",
                       "details": "Kim's sister; rae@mail.test"}]},
        headers=access("alex", "admin"),
    )  # fmt: skip
    assert r.status_code == 200, r.text
    assert any(c["name"] == "Rae" and c["fields"] for c in fake.books[""])
    rae = entry(client, AUTH, "Rae")
    assert "rae@" not in rae["details"] and rae["contact"]


def test_brain_asks_no_questions_directory_answers(setup):
    client, _ = setup
    alex = person(client, "alex", "admin")
    e = client.post(
        "/api/entries", json={"title": "Sam Lee", "kind": "person"}, headers=alex
    ).json()
    brain = client.app.state.brain
    assert brain.vet("@owner", "What is Sam's email address?", about=e["id"]) == "directory"
    assert brain.vet("@owner", "When is Sam's birthday?", about=e["id"]) == "directory"
    assert brain.vet("@owner", "How did you meet Sam?", about=e["id"]) is None


def test_other_lines_are_left_as_they_were():
    text = "- leads design\n- email: kim@x.test\n- likes tea"
    assert without_details(text, found_details(text)) == "- leads design\n- likes tea"


def test_details_about_a_member_go_to_your_own_contact_linked_to_their_card(setup):
    client, fake = setup
    alex = person(client, "alex", "admin")
    kim = client.post(
        "/api/entries",
        json={"title": "Kim Park", "kind": "person", "details": "Designer.\nPhone: +1 555 0199"},
        headers=alex,
    ).json()
    asyncio.run(client.app.state.analyzer.round())
    own = [c for c in fake.books[""] if c["name"] == "Kim Park"]
    assert len(own) == 1 and own[0]["linked"] == {"username": "kim"}
    assert [f["value"] for f in own[0]["fields"]] == ["+1 555 0199"]
    got = client.get(f"/api/entries/{kim['id']}", headers=alex).json()
    assert got["details"] == "Designer." and got["contact"]["contact_id"] == own[0]["id"]
    asyncio.run(client.app.state.analyzer.round())
    assert sum(c["name"] == "Kim Park" for c in fake.books[""]) == 1
