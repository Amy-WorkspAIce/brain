"""The AI Platform's Memory, moved into Brain: recall, learning from chat, and the import."""

from tests.conftest import AUTH, access, person


def test_recall_finds_what_a_message_is_about(client):
    alex = person(client, "alex", "admin")
    sam = person(client, "sam")
    client.post(
        "/api/entries",
        headers=sam,
        json={"title": "Website relaunch", "kind": "project", "details": "Due in March"},
    )
    client.post(
        "/api/entries",
        headers=sam,
        json={"title": "Kim Park", "kind": "person", "details": "Designer"},
    )
    client.post("/api/entries", headers=sam, json={"title": "Sourdough", "kind": "preference"})
    client.post(
        "/api/entries",
        headers=alex,
        json={"title": "Deploy bot", "shared": True, "details": "Runs from the ops runner"},
    )
    r = client.post(
        "/api/recall",
        headers=access("sam"),
        json={"query": "When is the relaunch due? Ask Kim Park"},
    ).json()
    assert [e["title"] for e in r["entries"]] == ["Kim Park", "Website relaunch"]
    assert r["total"] == 4 and r["kinds"]["project"] == 1
    assert all(e["whose"] == "yours" and not e["background"] for e in r["entries"])

    bot = client.post("/api/recall", headers=access("sam"), json={"query": "deploy bot"}).json()
    assert bot["entries"][0]["title"] == "Deploy bot" and bot["entries"][0]["background"]
    assert (
        client.post("/api/recall", headers=access("kim"), json={"query": "relaunch"}).json()[
            "entries"
        ]
        == []
    )


def test_learning_from_chat(client):
    sam_ui = person(client, "sam")
    sam = access("sam")
    old = client.post(
        "/api/entries", headers=sam_ui, json={"title": "Old job", "kind": "fact"}
    ).json()
    r = client.post(
        "/api/learn",
        headers=sam,
        json={
            "add": [
                {"title": "Maya", "kind": "person", "details": "Sam's daughter"},
                {"title": "Wifi", "kind": "fact", "details": "password is hunter2"},
            ],
            "links": [{"from": "Maya", "to": "Old job", "type": "related"}],
            "forget": [old["id"]],
            "source": {"app": "ai-platform", "id": "c1", "label": "Chat: weekend plans"},
        },
    ).json()
    actions = [(c["action"], c["text"]) for c in r["changes"]]
    assert ("removed", "Old job") in actions and ("remembered", "Maya: Sam's daughter") in actions
    assert not any("Wifi" in t for _, t in actions)
    entries = client.get("/api/entries", headers=sam_ui).json()
    assert [(e["title"], e["created_by"], e["source_label"]) for e in entries] == [
        ("Maya", "amy", "Chat: weekend plans")
    ]
    maya = entries[0]["id"]
    r = client.post(
        "/api/learn", headers=sam, json={"update": [{"id": maya, "details": "Daughter, 7"}]}
    )
    assert r.json()["changes"][0]["action"] == "updated"
    kim = access("kim")
    assert client.post("/api/learn", headers=kim, json={"forget": [maya]}).json()["changes"] == []

    client.put("/api/me/settings", headers=sam_ui, json={"ask_first": True})
    r = client.post(
        "/api/learn", headers=sam, json={"add": [{"title": "Tea", "kind": "preference"}]}
    )
    assert r.json()["changes"][0]["action"] == "proposed"


def test_import_old_memories(client):
    memories = [
        {"text": "Prefers concise answers", "category": "preferences"},
        {
            "text": "Runs an Unraid server with an RTX 2080 Ti and keeps media on it for the "
            "whole family to stream",
            "category": "setup",
        },
        {"text": "api key is sk-abcdefghijklmnop", "category": "general"},
    ]
    assert client.post(
        "/api/import/memories", headers=AUTH, json={"memories": memories}
    ).json() == {"imported": 2}
    alex = person(client, "alex", "admin")
    got = {e["title"]: e for e in client.get("/api/entries", headers=alex).json()}
    assert got["Prefers concise answers"]["kind"] == "preference"
    long = next(e for t, e in got.items() if t.startswith("Runs an Unraid"))
    assert long["title"].endswith("…") and "whole family" in long["details"]
    assert client.post(
        "/api/import/memories", headers=AUTH, json={"memories": memories}
    ).json() == {"imported": 2}
    client.app.state.brain.self_entry("@owner")
    after = client.get("/api/entries", headers=alex).json()
    assert len(after) == 3 and [e["title"] for e in after if e["you"]] == ["alex"]
