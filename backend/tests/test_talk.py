"""Brain 0.9: talk a question or an entry through with Amy (AMY-203, AMY-204, AMY-205), and
people you tell Brain about land in Directory (AMY-206)."""

import asyncio
import json

import httpx
import pytest
from amy_common.ai import AIClient
from fastapi.testclient import TestClient

from app.brain import OWNER, as_amy
from app.config import Settings
from app.main import create_app
from tests.conftest import SECRET, person
from tests.test_directory_source import FakeDirectory


@pytest.fixture
def talking(tmp_path, monkeypatch):
    """Brain with an AI Platform whose replies the test lines up, and a Directory."""
    replies: list[dict] = []
    prompts: list[list[dict]] = []

    async def complete(self, model, messages, **options):
        prompts.append(messages)
        return json.dumps(replies.pop(0))

    monkeypatch.setattr(AIClient, "complete", complete)
    fake = FakeDirectory()
    settings = Settings(
        data_dir=tmp_path, api_key="test-key", hub_secret=SECRET, static_dir=tmp_path / "none",
        ai_url="http://ai", ai_key="k", directory_url="http://directory", directory_key="dk",
    )  # fmt: skip
    app = create_app(
        settings, http=httpx.AsyncClient(transport=httpx.MockTransport(fake.handle)), analyze=False
    )
    with TestClient(app) as c:
        c.app.state.brain.db.set_meta("ai_model", "test-model")
        yield c, replies, prompts, fake


def ask_about_lauren(client, headers) -> dict:
    brain = client.app.state.brain
    client.get("/api/entries", headers=headers)
    q = brain.db.insert(
        "questions",
        {
            "id": "q-lauren",
            "owner": OWNER,
            "text": "Tell me about Lauren, your sister?",
            "topic": "family",
            "about": None,
            "why": "Lauren has no entry yet",
            "weight": 1,
            "status": "open",
            "created_at": 1.0,
            "subject": json.dumps(
                {"title": "Lauren", "kind": "person", "link": "family_of", "to_you": True}
            ),
        },
    )
    return q


def talk(client, headers, kind, ref, text):
    r = client.post("/api/talks", json={"kind": kind, "ref": ref, "text": text}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_a_question_back_gets_a_follow_up_not_an_entry(talking):
    client, replies, prompts, _ = talking
    alex = person(client, "alex", "admin")
    ask_about_lauren(client, alex)
    replies.append(
        {"reply": "Sure! Is she older or younger, and where does she live?", "ask": True}
    )
    t = talk(client, alex, "question", "q-lauren", "What do you want to know?")
    assert t["status"] == "open" and t["proposal"] is None
    assert t["messages"][-1]["role"] == "amy" and "older or younger" in t["messages"][-1]["text"]
    assert client.get("/api/entries?q=Lauren", headers=alex).json() == []
    assert "Tell me about Lauren" in prompts[0][1]["content"]

    replies.append(
        {
            "reply": "I'll remember Lauren is your older sister and lives in Denver.",
            "changes": {
                "add": [
                    {
                        "title": "Lauren",
                        "kind": "person",
                        "details": "Older sister. Lives in Denver.",
                    }
                ],
                "links": [{"from": "Lauren", "to": "me", "type": "family_of"}],
            },
        }
    )
    t = talk(client, alex, "question", "q-lauren", "She's older than me and lives in Denver")
    assert t["proposal"]["lines"][0].startswith("Add person “Lauren”")
    assert "Them: What do you want to know?" in prompts[1][1]["content"]

    saved = client.post(f"/api/talks/{t['id']}/save", headers=alex).json()
    assert saved["status"] == "done"
    assert {c["action"] for c in saved["changes"]} == {"remembered", "linked"}
    lauren = [
        e for e in client.get("/api/entries?q=Lauren", headers=alex).json() if e["kind"] == "person"
    ]
    assert lauren[0]["details"] == "Older sister. Lives in Denver."
    answered = client.get("/api/questions?status=answered", headers=alex).json()["questions"]
    assert answered[0]["id"] == "q-lauren"
    assert answered[0]["answer"] == "She's older than me and lives in Denver"
    assert "Link Lauren family of you" in t["proposal"]["lines"]


def test_answer_again_undoes_what_the_answer_changed(talking):
    client, replies, _, fake = talking
    alex = person(client, "alex", "admin")
    ask_about_lauren(client, alex)
    replies.append(
        {
            "reply": "Noted.",
            "changes": {
                "add": [{"title": "Lauren", "kind": "person", "details": "Younger sister."}]
            },
        }
    )
    t = talk(client, alex, "question", "q-lauren", "She's my younger sister")
    client.post(f"/api/talks/{t['id']}/save", headers=alex)
    assert client.get("/api/entries?q=Lauren", headers=alex).json()

    assert [c for c in fake.books[""] if c["name"] == "Lauren"]
    again = client.post("/api/questions/q-lauren/again", headers=alex).json()
    assert again["undone"] >= 1 and again["kept"] == []
    asyncio.run(client.app.state.analyzer.sync_directory())
    assert not [c for c in fake.books[""] if c["name"] == "Lauren"]
    assert again["messages"][0] == again["messages"][0] | {
        "text": "She's my younger sister",
        "earlier": True,
    }
    assert not [
        e for e in client.get("/api/entries?q=Lauren", headers=alex).json() if e["kind"] == "person"
    ]
    open_qs = client.get("/api/questions", headers=alex).json()["questions"]
    assert [q["id"] for q in open_qs] == ["q-lauren"]
    current = client.get("/api/talks?kind=question&ref=q-lauren", headers=alex).json()
    assert current["id"] == again["id"]

    replies.append(
        {
            "reply": "Got it, older.",
            "changes": {"add": [{"title": "Lauren", "kind": "person", "details": "Older sister."}]},
        }
    )
    t = talk(client, alex, "question", "q-lauren", "Sorry, she's older")
    client.post(f"/api/talks/{t['id']}/save", headers=alex)
    answered = client.get("/api/questions?status=answered", headers=alex).json()["questions"]
    assert answered[0]["answer"] == "Sorry, she's older"


def test_a_plain_answer_can_be_taken_back_too(talking):
    client, _, _, _ = talking
    alex = person(client, "alex", "admin")
    ask_about_lauren(client, alex)
    client.post("/api/questions/q-lauren/answer", json={"answer": "My older sister"}, headers=alex)
    assert [
        e for e in client.get("/api/entries?q=Lauren", headers=alex).json() if e["kind"] == "person"
    ]
    client.post("/api/questions/q-lauren/again", headers=alex)
    assert not [
        e for e in client.get("/api/entries?q=Lauren", headers=alex).json() if e["kind"] == "person"
    ]


def test_i_dont_know_sets_the_question_aside_without_asking_the_model(talking):
    client, replies, prompts, _ = talking
    alex = person(client, "alex", "admin")
    ask_about_lauren(client, alex)
    t = talk(client, alex, "question", "q-lauren", "I don't know")
    assert t["status"] == "done" and prompts == []
    skipped = client.get("/api/questions?status=skipped", headers=alex).json()["questions"]
    assert skipped[0]["reason_text"] == "You said you didn't know."
    again = client.post("/api/questions/q-lauren/again", headers=alex).json()
    assert again["undone"] == 0
    assert [q["id"] for q in client.get("/api/questions", headers=alex).json()["questions"]] == [
        "q-lauren"
    ]
    assert client.post("/api/questions/q-lauren/again", headers=alex).status_code == 400


def test_correcting_an_entry_through_a_talk(talking):
    client, replies, _, _ = talking
    alex = person(client, "alex", "admin")
    kim = person(client, "kim")
    e = client.post(
        "/api/entries",
        json={"title": "Acme", "kind": "person", "details": "Sam's employer since 2019."},
        headers=alex,
    ).json()
    hers = client.post(
        "/api/entries", json={"title": "Kim's note", "kind": "fact"}, headers=kim
    ).json()
    replies.append(
        {
            "reply": "I'll make Acme an organization and say Sam joined in 2021.",
            "changes": {
                "update": [
                    {
                        "id": e["id"],
                        "kind": "organization",
                        "details": "Sam's employer since 2021.",
                    },
                    {"id": hers["id"], "details": "not yours to change"},
                ],
                "forget": [hers["id"]],
            },
        }
    )
    t = talk(client, alex, "entry", e["id"], "Acme is a company, and Sam joined in 2021, not 2019")
    assert len(t["proposal"]["lines"]) == 1 and "organization" in t["proposal"]["lines"][0]
    client.post(f"/api/talks/{t['id']}/save", headers=alex)
    got = client.get(f"/api/entries/{e['id']}", headers=alex).json()
    assert got["kind"] == "organization" and got["details"] == "Sam's employer since 2021."
    assert client.get(f"/api/entries/{hers['id']}", headers=kim).json()["details"] == ""

    change = next(
        a for a in client.get("/api/activity", headers=alex).json() if a["action"] == "changed"
    )
    client.post(f"/api/activity/{change['id']}/undo", headers=alex)
    back = client.get(f"/api/entries/{e['id']}", headers=alex).json()
    assert back["kind"] == "person" and "2019" in back["details"]


def test_nothing_is_saved_when_the_talk_is_dropped(talking):
    client, replies, _, _ = talking
    alex = person(client, "alex", "admin")
    e = client.post(
        "/api/entries", json={"title": "Acme", "kind": "organization"}, headers=alex
    ).json()
    replies.append({"reply": "Forget it?", "changes": {"forget": [e["id"]]}})
    t = talk(client, alex, "entry", e["id"], "This is wrong")
    assert client.post(f"/api/talks/{t['id']}/drop", headers=alex).json()["status"] == "dropped"
    assert client.post(f"/api/talks/{t['id']}/save", headers=alex).status_code == 400
    assert client.get(f"/api/entries/{e['id']}", headers=alex).status_code == 200


def test_someone_else_cannot_talk_about_your_entry(talking):
    client, _, _, _ = talking
    alex = person(client, "alex", "admin")
    kim = person(client, "kim")
    e = client.post(
        "/api/entries", json={"title": "Acme", "kind": "organization"}, headers=alex
    ).json()
    r = client.post("/api/talks", json={"kind": "entry", "ref": e["id"], "text": "hi"}, headers=kim)
    assert r.status_code in (403, 404)


def test_without_the_ai_platform_an_answer_is_saved_as_written(tmp_path):
    settings = Settings(
        data_dir=tmp_path, api_key="test-key", hub_secret=SECRET, static_dir=tmp_path / "none"
    )
    with TestClient(create_app(settings, analyze=False)) as client:
        alex = person(client, "alex", "admin")
        ask_about_lauren(client, alex)
        t = talk(client, alex, "question", "q-lauren", "My older sister, in Denver")
        assert "as you wrote it" in t["messages"][-1]["text"]
        client.post(f"/api/talks/{t['id']}/save", headers=alex)
        lauren = [
            e
            for e in client.get("/api/entries?q=Lauren", headers=alex).json()
            if e["kind"] == "person"
        ]
        assert "Denver" in lauren[0]["details"]
        e = client.post("/api/entries", json={"title": "Acme"}, headers=alex).json()
        t = talk(client, alex, "entry", e["id"], "This is wrong")
        assert t["proposal"] is None and "change the entry directly" in t["messages"][-1]["text"]


def test_someone_you_tell_brain_about_is_added_to_directory(talking):
    client, _, _, fake = talking
    alex = person(client, "alex", "admin")
    ask_about_lauren(client, alex)
    client.post("/api/questions/q-lauren/answer", json={"answer": "My older sister"}, headers=alex)
    lauren = next(c for c in fake.books[""] if c["name"] == "Lauren")
    assert lauren["tags"] == ["Brain"]
    entry = next(
        e for e in client.get("/api/entries?q=Lauren", headers=alex).json() if e["kind"] == "person"
    )
    assert (
        client.get(f"/api/entries/{entry['id']}", headers=alex).json()["contact"]["name"]
        == "Lauren"
    )
    added = next(
        a
        for a in client.get("/api/activity", headers=alex).json()
        if a["action"] == "contact_added"
    )
    assert added["summary"] == "Added Lauren to your contacts in Directory"

    client.post(f"/api/activity/{added['id']}/undo", headers=alex)
    assert client.get(f"/api/entries/{entry['id']}", headers=alex).json()["contact"] is None
    asyncio.run(client.app.state.analyzer.sync_directory())
    assert not [c for c in fake.books[""] if c["name"] == "Lauren"]
    asyncio.run(client.app.state.analyzer.sync_directory())
    assert not [c for c in fake.books[""] if c["name"] == "Lauren"]

    r = client.post(f"/api/entries/{entry['id']}/contact", headers=alex)
    assert r.status_code == 200 and r.json()["contact"]["name"] == "Lauren"

    fake.books[""] = [c for c in fake.books[""] if c["name"] != "Lauren"]
    asyncio.run(client.app.state.analyzer.sync_directory())
    assert not [c for c in fake.books[""] if c["name"] == "Lauren"]
    assert client.get(f"/api/entries/{entry['id']}", headers=alex).json()["contact"] is None


def test_people_read_about_in_documents_are_only_added_when_asked(talking):
    client, _, _, fake = talking
    alex = person(client, "alex", "admin")
    brain = client.app.state.brain
    with as_amy():
        e = brain.add(
            "Scry", "person", "A character in the story", source={"app": "docs", "id": "d1"}
        )
    asyncio.run(client.app.state.analyzer.sync_directory())
    assert not [c for c in fake.books[""] if c["name"] == "Scry"]
    me = client.post("/api/entries", json={"title": "Jo", "kind": "person"}, headers=alex).json()
    assert [c for c in fake.books[""] if c["name"] == "Jo"]
    assert client.delete(f"/api/entries/{me['id']}/contact", headers=alex).status_code == 204
    assert client.get(f"/api/entries/{me['id']}", headers=alex).json()["contact"] is None
    r = client.post(f"/api/entries/{e['id']}/contact", headers=alex)
    assert r.json()["contact"]["name"] == "Scry"
