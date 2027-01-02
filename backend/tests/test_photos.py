"""Brain asks about the people and albums in a person's own Immich photos, read through
Directory (AMY-279)."""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.photos_source import same_person, when
from tests.conftest import SECRET, person

KIM = "11111111-1111-1111-1111-111111111111"
LAUREN = "22222222-2222-2222-2222-222222222222"
FACE = "33333333-3333-3333-3333-333333333333"
SHY = "44444444-4444-4444-4444-444444444444"
ME = "55555555-5555-5555-5555-555555555555"
LISBON = "66666666-6666-6666-6666-666666666666"
ROLL = "77777777-7777-7777-7777-777777777777"


class FakeDirectory:
    """Contacts and Immich per Directory user ('' is the main key: the install's owner)."""

    def __init__(self):
        self.connected = {"": True, "kim": False}
        self.books: dict[str, list[dict]] = {
            "": [
                {"id": "c-me", "name": "Alexander James Van Matre", "member": "alex",
                 "mine": True, "you": True, "fields": [],
                 "immich": {"type": "person", "id": ME, "name": "Alex Van Matre"}},
                {"id": "c-lauren", "name": "Lauren Nicole Van Matre", "member": None,
                 "mine": True, "fields": []},
            ],
        }  # fmt: skip
        self.people = [
            {"id": ME, "name": "Alex Van Matre"},
            {"id": KIM, "name": "Kim Park"},
            {"id": LAUREN, "name": "Lauren"},
            {"id": FACE, "name": ""},
            {"id": SHY, "name": ""},
        ]
        self.summaries = {
            KIM: {"photos": 240, "albums": [{"name": "Lisbon 2024"}, {"name": "Christmas 2025"}]},
            LAUREN: {"photos": 500, "albums": []},
            FACE: {"photos": 85, "albums": [{"name": "Recents"}]},
            SHY: {"photos": 4, "albums": [{"name": "Lisbon 2024"}]},
            ME: {"photos": 900, "albums": []},
        }
        self.albums = [
            {"id": LISBON, "name": "Lisbon 2024", "count": 312, "start_date": "2024-06-01T10:00",
             "end_date": "2024-06-09T10:00", "open_url": "http://immich/albums/l"},
            {"id": ROLL, "name": "Camera Roll", "count": 5000, "start_date": "2025-01-01T00:00"},
        ]  # fmt: skip
        self.linked: list[tuple[str, str, str]] = []
        self.calls: list[tuple[str, str, str]] = []

    def handle(self, req: httpx.Request) -> httpx.Response:
        assert req.headers["authorization"] == "Bearer dk"
        who = req.headers.get("x-amy-as", "")
        path = req.url.path
        self.calls.append((req.method, path, who))
        book = self.books.setdefault(who, [])
        if path == "/api/immich":
            return httpx.Response(200, json={"connected": self.connected.get(who, False)})
        if path.startswith("/api/immich") and not self.connected.get(who, False):
            return httpx.Response(409, json={"detail": "Connect your Immich first."})
        if path == "/api/immich/people":
            assert req.url.params.get("unnamed") == "true"
            return httpx.Response(200, json=self.people)
        if path.startswith("/api/immich/people/") and path.endswith("/summary"):
            pid = path.split("/")[4]
            return httpx.Response(200, json={"id": pid} | self.summaries[pid])
        if path.startswith("/api/immich/people/") and path.endswith("/face"):
            return httpx.Response(200, content=b"jpg", headers={"content-type": "image/jpeg"})
        if path == "/api/immich/albums":
            return httpx.Response(200, json=self.albums)
        if path == "/api/directory":
            return httpx.Response(200, json=[])
        if path == "/api/contacts" and req.method == "GET":
            return httpx.Response(200, json=book)
        if path == "/api/contacts" and req.method == "POST":
            body = json.loads(req.content)
            c = {"id": f"c-new-{len(book)}", "name": body["name"], "member": None, "mine": True,
                 "fields": [], "tags": body.get("tags", [])}  # fmt: skip
            book.append(c)
            return httpx.Response(201, json=c)
        if path.endswith("/immich") and req.method == "POST":
            cid = path.split("/")[3]
            body = json.loads(req.content)
            c = next(c for c in book if c["id"] == cid)
            c["immich"] = {"type": body["type"], "id": body["id"], "name": ""}
            self.linked.append((who, cid, body["id"]))
            return httpx.Response(200, json=c)
        if path.startswith("/api/contacts/"):
            cid = path.split("/")[3]
            c = next((c for c in book if c["id"] == cid), None)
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
        alex = person(c, "alex", "admin")
        r = c.post("/api/entries", json={"title": "Lauren Nicole Van Matre", "kind": "person",
                                          "details": "My sister."}, headers=alex)  # fmt: skip
        assert r.status_code == 201, r.text
        yield c, fake, alex


def look(client) -> dict:
    return asyncio.run(client.app.state.analyzer.photos.round(force=True))


def photo_questions(client, headers, status="open") -> list[dict]:
    qs = client.get(f"/api/questions?status={status}", headers=headers).json()["questions"]
    return [q for q in qs if q.get("photo")]


def test_names_match_the_way_people_write_them():
    assert same_person("Lauren", "Lauren Nicole Van Matre")
    assert same_person("Alex Van Matre", "Alexander James Van Matre")
    assert not same_person("Kim Park", "Kim Lee")
    assert not same_person("Al", "Alexander")
    assert when("2024-06-01T10:00", "2024-08-09T10:00") == " from June to August 2024"


def test_it_asks_about_people_it_doesnt_know_biggest_first(setup):
    client, fake, alex = setup
    assert look(client)["asked"] == 3
    qs = photo_questions(client, alex)
    texts = [q["text"] for q in qs]
    assert "Who is Kim Park? They're in 240 of your photos (Lisbon 2024, Christmas 2025)." in texts
    assert "Who's this? They're in 85 of your photos." in texts
    assert "What was “Lisbon 2024”?" in texts
    assert not any("Lauren" in t or "Alex" in t for t in texts)
    assert not any("4 of your photos" in t for t in texts)
    kim = next(q for q in qs if "Kim" in q["text"])
    assert kim["photo"] == {"kind": "person", "name": "Kim Park", "photos": 240,
                            "albums": ["Lisbon 2024", "Christmas 2025"], "face": True}  # fmt: skip
    assert kim["from"] == "Your photos in Immich"
    album = next(q for q in qs if "Lisbon" in q["text"] and q["photo"]["kind"] == "album")
    assert album["why"] == "An album of 312 photos from June 2024 in your Immich."
    assert (
        client.get(f"/api/questions/{kim['id']}/face", headers=alex)
        .json()["face"]
        .startswith("data:image/jpeg;base64,")
    )
    assert look(client)["asked"] == 0


def test_naming_someone_makes_a_real_person_and_links_their_face(setup):
    client, fake, alex = setup
    look(client)
    face = next(q for q in photo_questions(client, alex) if q["photo"]["kind"] == "face")
    r = client.post(f"/api/questions/{face['id']}/who",
                    json={"name": "Sam Lee", "note": "My climbing partner."},
                    headers=alex)  # fmt: skip
    assert r.status_code == 200, r.text
    e = client.get(f"/api/entries/{r.json()['entry']}", headers=alex).json()
    assert e["title"] == "Sam Lee" and e["human"]
    assert "In 85 of your photos." in e["details"] and "My climbing partner." in e["details"]
    assert any(cid.startswith("c-new") and pid == FACE for _, cid, pid in fake.linked)
    answered = photo_questions(client, alex, "answered")
    assert [q["id"] for q in answered] == [face["id"]]


def test_a_named_person_can_be_answered_in_plain_words(setup):
    client, fake, alex = setup
    look(client)
    kim = next(q for q in photo_questions(client, alex) if "Kim" in q["text"])
    r = client.post(f"/api/questions/{kim['id']}/answer", json={"answer": "We worked together at Acme."},
                    headers=alex)  # fmt: skip
    assert r.status_code == 200, r.text
    e = client.get(f"/api/entries/{r.json()['entry']}", headers=alex).json()
    assert e["title"] == "Kim Park"
    assert "We worked together at Acme." in e["details"]
    assert any(pid == KIM for _, _, pid in fake.linked)


def test_not_someone_i_know_is_final(setup):
    client, fake, alex = setup
    look(client)
    face = next(q for q in photo_questions(client, alex) if q["photo"]["kind"] == "face")
    r = client.post(f"/api/questions/{face['id']}/who", json={"not_known": True}, headers=alex)
    assert r.json()["not_known"] is True
    fake.summaries[SHY]["photos"] = 90
    client.post(f"/api/questions/{face['id']}/skip", json={}, headers=alex)
    for q in photo_questions(client, alex):
        client.post(f"/api/questions/{q['id']}/skip", json={}, headers=alex)
    look(client)
    again = [q["text"] for q in photo_questions(client, alex)]
    assert "Who's this? They're in 85 of your photos." not in again
    assert "Who's this? They're in 90 of your photos (Lisbon 2024)." in again
    assert not any("Kim" in t for t in again)
    assert not fake.linked


def test_picking_someone_already_in_brain_links_them(setup):
    client, fake, alex = setup
    look(client)
    lauren = [e for e in client.get("/api/entries", headers=alex).json()
              if e["title"] == "Lauren Nicole Van Matre"][0]  # fmt: skip
    face = next(q for q in photo_questions(client, alex) if q["photo"]["kind"] == "face")
    r = client.post(f"/api/questions/{face['id']}/who", json={"entry_id": lauren["id"]},
                    headers=alex)  # fmt: skip
    assert r.json()["entry"] == lauren["id"]
    assert ("", "c-lauren", FACE) in fake.linked


def test_others_photos_stay_theirs_and_nothing_breaks_without_immich(setup):
    client, fake, alex = setup
    kim = person(client, "kim")
    client.post("/api/entries", json={"title": "Chess club", "kind": "organization"}, headers=kim)
    look(client)
    assert not photo_questions(client, kim)
    assert not any(who == "kim" and "/summary" in path for _, path, who in fake.calls)
    assert client.get("/api/me/settings", headers=kim).json()["photos"]["state"] == "not_connected"
    assert client.get("/api/me/settings", headers=alex).json()["photos"]["state"] == "linked"
    qid = photo_questions(client, alex)[0]["id"]
    assert client.get(f"/api/questions/{qid}/face", headers=kim).status_code == 404


def test_turning_it_off_stops_the_questions(setup):
    client, fake, alex = setup
    r = client.put("/api/me/settings", json={"ask_photos": False}, headers=alex)
    assert r.json()["ask_photos"] is False
    assert look(client)["asked"] == 0
    r = client.put("/api/me/settings", json={"ask_photos": True}, headers=alex)
    assert photo_questions(client, alex)


def test_without_directory_the_setting_says_what_it_would_do(client):
    me = person(client, "alex", "admin")
    assert client.get("/api/me/settings", headers=me).json()["photos"]["state"] == "no_directory"
