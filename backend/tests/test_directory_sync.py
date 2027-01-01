"""Brain and Directory kept in step both ways (AMY-233): merges, relationships, renames and
"Not a contact" reach Directory, and Directory's merges and relationships reach Brain."""

import asyncio
import copy
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.directory_source import to_directory
from app.main import create_app
from tests.conftest import SECRET, person
from tests.test_directory_source import FakeDirectory


class FullDirectory(FakeDirectory):
    """Adds what keeping in step needs: renames, merges (with undo and the merged-into
    redirect) and relationships."""

    def __init__(self):
        super().__init__()
        self.relations: dict[str, list[dict]] = {}
        self.merged: dict[str, str] = {}
        self.undo_log: dict[str, dict] = {}
        self.removed: dict[str, dict] = {}
        self.n = 0

    def next_id(self, prefix: str) -> str:
        self.n += 1
        return f"{prefix}-{self.n}"

    def handle(self, req: httpx.Request) -> httpx.Response:
        who = req.headers.get("x-amy-as", "")
        path = req.url.path
        book = self.books.setdefault(who, [])
        rels = self.relations.setdefault(who, [])
        if path == "/api/relations" and req.method == "GET":
            self.calls.append((req.method, path, who))
            return httpx.Response(200, json=rels)
        if path == "/api/relations" and req.method == "POST":
            self.calls.append((req.method, path, who))
            body = json.loads(req.content)
            rel = {"id": self.next_id("r"), "from_id": body["from_id"], "to_id": body["to_id"],
                   "type": body["type"]}  # fmt: skip
            rels.append(rel)
            return httpx.Response(201, json={"relation_id": rel["id"]})
        if path.startswith("/api/relations/") and req.method == "DELETE":
            self.calls.append((req.method, path, who))
            rels[:] = [r for r in rels if r["id"] != path.split("/")[3]]
            return httpx.Response(204)
        if path == "/api/duplicates/merge":
            self.calls.append((req.method, path, who))
            body = json.loads(req.content)
            return self.merge(who, body["merge"], body["into"])
        if path.startswith("/api/activity/") and path.endswith("/undo"):
            self.calls.append((req.method, path, who))
            saved = self.undo_log.pop(path.split("/")[3], None)
            if saved is None:
                return httpx.Response(400, json={"detail": "already undone"})
            self.books[who] = saved["book"]
            self.relations[who] = saved["relations"]
            return httpx.Response(204)
        if path == "/api/contacts/removed":
            self.calls.append((req.method, path, who))
            wanted = req.url.params.get("ids", "").split(",")
            return httpx.Response(
                200, json={"removed": {i: self.removed[i] for i in wanted if i in self.removed}}
            )
        if path.startswith("/api/contacts/") and req.method == "PATCH":
            self.calls.append((req.method, path, who))
            c = next(c for c in book if c["id"] == path.split("/")[3])
            c.update(json.loads(req.content))
            return httpx.Response(200, json=c)
        if path.startswith("/api/contacts/") and req.method == "GET":
            cid = path.split("/")[3]
            if not any(c["id"] == cid for c in book + self.public) and cid in self.merged:
                self.calls.append((req.method, path, who))
                into = next(c for c in book if c["id"] == self.merged[cid])
                return httpx.Response(200, json=into | {"merged_from": cid})
        return super().handle(req)

    def merge(self, who: str, gone_id: str, into_id: str) -> httpx.Response:
        book = self.books[who]
        gone = next((c for c in book if c["id"] == gone_id), None)
        if gone is None or not any(c["id"] == into_id for c in book):
            return httpx.Response(404, json={"detail": "No such contact."})
        activity = self.next_id("a")
        self.undo_log[activity] = {
            "book": copy.deepcopy(book),
            "relations": copy.deepcopy(self.relations.get(who, [])),
        }
        book.remove(gone)
        for r in self.relations.get(who, []):
            r["from_id"] = into_id if r["from_id"] == gone_id else r["from_id"]
            r["to_id"] = into_id if r["to_id"] == gone_id else r["to_id"]
        self.merged[gone_id] = into_id
        into = next(c for c in book if c["id"] == into_id)
        return httpx.Response(200, json=into | {"activity_id": activity})

    def did(self, method: str, start: str) -> list[tuple]:
        return [c for c in self.calls if c[0] == method and c[1].startswith(start)]


@pytest.fixture
def setup(tmp_path):
    fake = FullDirectory()
    settings = Settings(
        data_dir=tmp_path, api_key="test-key", hub_secret=SECRET, static_dir=tmp_path / "none",
        directory_url="http://directory", directory_key="dk",
    )  # fmt: skip
    app = create_app(
        settings, http=httpx.AsyncClient(transport=httpx.MockTransport(fake.handle)), analyze=False
    )
    with TestClient(app) as c:
        yield c, fake


def add(client, headers, title, details=""):
    return client.post(
        "/api/entries", json={"title": title, "kind": "person", "details": details},
        headers=headers,
    ).json()  # fmt: skip


def sync(client):
    asyncio.run(client.app.state.analyzer.sync_directory())


def contact_of(client, headers, entry_id):
    return client.get(f"/api/entries/{entry_id}", headers=headers).json()["contact"]


def test_link_types_map_to_directory_relationships():
    assert to_directory("sibling_of") == ("sibling", False)
    assert to_directory("child_of") == ("parent", True)
    assert to_directory("grandparent_of") == ("family", False)
    assert to_directory("married_to") == ("partner", False)
    assert to_directory("reports_to") == ("manages", True)
    assert to_directory("works_at") is None and to_directory("knows") is None


def test_merging_two_people_merges_their_contacts_and_undo_takes_it_back(setup):
    client, fake = setup
    alex = person(client, "alex", "admin")
    sam = add(client, alex, "Sam Lee")
    sammy = add(client, alex, "Sammy", "sammy@home.test")
    sync(client)
    assert contact_of(client, alex, sam["id"])["contact_id"] == "c-sam"
    sammy_contact = contact_of(client, alex, sammy["id"])["contact_id"]

    kept = client.post(f"/api/entries/{sammy['id']}/merge", json={"into": sam["id"]},
                       headers=alex).json()  # fmt: skip
    assert kept["contact"]["contact_id"] == "c-sam"
    assert [c["id"] for c in fake.books[""]].count(sammy_contact) == 0
    merged = next(a for a in client.get("/api/activity", headers=alex).json()
                  if a["action"] == "merged")  # fmt: skip
    assert "contacts in Directory" in merged["summary"]

    jo = add(client, alex, "Jo Lee")
    sync(client)
    client.post("/api/duplicates/relate", json={"a": jo["id"], "b": sam["id"],
                "type": "sibling_of"}, headers=alex)  # fmt: skip
    assert len(fake.relations[""]) == 1

    client.post(f"/api/activity/{merged['id']}/undo", headers=alex)
    sync(client)
    assert len(fake.relations[""]) == 1
    links = client.get(f"/api/entries/{sam['id']}", headers=alex).json()["links"]
    assert [x["type"] for x in links] == ["sibling_of"]
    assert fake.did("POST", "/api/activity/")
    assert any(c["id"] == sammy_contact for c in fake.books[""])
    assert contact_of(client, alex, sammy["id"])["contact_id"] == sammy_contact
    assert contact_of(client, alex, sam["id"])["contact_id"] == "c-sam"


def test_merge_with_only_one_contact_keeps_the_link_and_asks_directory_nothing(setup):
    client, fake = setup
    alex = person(client, "alex", "admin")
    sam = add(client, alex, "Sam Lee")
    sync(client)
    other = client.post("/api/entries", json={"title": "S. Lee", "kind": "person"},
                        headers=alex).json()  # fmt: skip
    client.delete(f"/api/entries/{other['id']}/contact", headers=alex)
    kept = client.post(f"/api/entries/{sam['id']}/merge", json={"into": other["id"]},
                       headers=alex).json()  # fmt: skip
    assert kept["contact"]["contact_id"] == "c-sam"
    assert not fake.did("POST", "/api/duplicates/merge")


def test_relationships_go_to_directory_and_come_back(setup):
    client, fake = setup
    alex = person(client, "alex", "admin")
    sam = add(client, alex, "Sam Lee")
    jo = add(client, alex, "Jo Lee")
    sync(client)
    jo_contact = contact_of(client, alex, jo["id"])["contact_id"]

    lk = client.post("/api/duplicates/relate", json={"a": jo["id"], "b": sam["id"],
                     "type": "sibling_of"}, headers=alex).json()  # fmt: skip
    assert fake.relations[""] == [
        {"id": fake.relations[""][0]["id"], "from_id": jo_contact, "to_id": "c-sam",
         "type": "sibling"}
    ]  # fmt: skip
    sync(client)
    assert len(fake.relations[""]) == 1

    client.delete(f"/api/links/{lk['id']}", headers=alex)
    assert fake.relations[""] == []

    fake.relations[""].append(
        {"id": "r-dir", "from_id": "c-sam", "to_id": jo_contact, "type": "partner"}
    )
    sync(client)
    learned = [x for x in client.get(f"/api/entries/{sam['id']}", headers=alex).json()["links"]
               if x["type"] == "partner_of"]  # fmt: skip
    assert len(learned) == 1 and learned[0]["other"]["id"] == jo["id"]
    sync(client)
    assert len(fake.relations[""]) == 1

    fake.relations[""].clear()
    sync(client)
    links = client.get(f"/api/entries/{sam['id']}", headers=alex).json()["links"]
    assert not [x for x in links if x["type"] == "partner_of"]


def test_relationship_types_that_mean_nothing_to_directory_stay_in_brain(setup):
    client, fake = setup
    alex = person(client, "alex", "admin")
    sam = add(client, alex, "Sam Lee")
    jo = add(client, alex, "Jo Lee")
    sync(client)
    client.post("/api/links", json={"from": sam["id"], "to": jo["id"], "type": "knows"},
                headers=alex)  # fmt: skip
    assert fake.relations.get("", []) == []
    r = client.post("/api/duplicates/relate", json={"a": sam["id"], "b": jo["id"],
                    "type": "owns"}, headers=alex)  # fmt: skip
    assert r.status_code == 400


def test_renames_go_both_ways(setup):
    client, fake = setup
    alex = person(client, "alex", "admin")
    jo = add(client, alex, "Jo Lee")
    sync(client)
    cid = contact_of(client, alex, jo["id"])["contact_id"]

    client.patch(f"/api/entries/{jo['id']}", json={"title": "Joanna Lee"}, headers=alex)
    assert next(c for c in fake.books[""] if c["id"] == cid)["name"] == "Joanna Lee"

    next(c for c in fake.books[""] if c["id"] == cid)["name"] = "Jo Park"
    sync(client)
    assert client.get(f"/api/entries/{jo['id']}", headers=alex).json()["title"] == "Jo Park"
    assert contact_of(client, alex, jo["id"])["contact_id"] == cid


def test_a_merge_in_directory_merges_the_people_in_brain(setup):
    client, fake = setup
    alex = person(client, "alex", "admin")
    sam = add(client, alex, "Sam Lee")
    sammy = add(client, alex, "Sammy")
    sync(client)
    sammy_contact = contact_of(client, alex, sammy["id"])["contact_id"]
    fake.merge("", sammy_contact, "c-sam")
    sync(client)
    titles = [e["title"] for e in client.get("/api/entries", headers=alex).json()]
    assert "Sammy" not in titles and "Sam Lee" in titles
    assert contact_of(client, alex, sam["id"])["contact_id"] == "c-sam"


def test_not_a_contact_takes_out_the_contact_brain_added(setup):
    client, fake = setup
    alex = person(client, "alex", "admin")
    jo = add(client, alex, "Jo Lee")
    sync(client)
    cid = contact_of(client, alex, jo["id"])["contact_id"]
    client.delete(f"/api/entries/{jo['id']}/contact", headers=alex)
    assert not any(c["id"] == cid for c in fake.books[""])
    assert contact_of(client, alex, jo["id"]) is None


def test_a_person_who_stops_being_a_person_is_unlinked(setup):
    client, fake = setup
    alex = person(client, "alex", "admin")
    sam = add(client, alex, "Sam Lee")
    jo = add(client, alex, "Jo Lee")
    sync(client)
    client.post("/api/duplicates/relate", json={"a": jo["id"], "b": sam["id"],
                "type": "friend_of"}, headers=alex)  # fmt: skip
    assert len(fake.relations[""]) == 1
    client.patch(f"/api/entries/{jo['id']}", json={"kind": "topic"}, headers=alex)
    assert contact_of(client, alex, jo["id"]) is None
    assert fake.relations[""] == []
    assert any(c["name"] == "Jo Lee" for c in fake.books[""])
