"""Brain 0.4: a You entry in every brain, chat learning checked in code, questions from gaps,
and possible duplicates that are really related."""

import asyncio

from tests.conftest import access, person

JUNK = [
    {
        "title": "Intel Arc Pro B70 (fact):",
        "kind": "fact",
        "details": "User found Intel Arc Pro B70 cards (~$1,299) with 32GB VRAM and XMX AI "
        "engines. Assistant compared them favorably to RTX 4090 for local inference due to "
        "price/VRAM ratio but noted lack of CUDA ecosystem.",
    },
    {
        "title": "Intel Arc Pro line (fact):",
        "kind": "topic",
        "details": "User asked about Arc Pro cards; they exist as a pro alternative with XMX AI "
        "engines, though less mature than NVIDIA's CUDA for training.",
    },
    {
        "title": "Quadro RTX 6000",
        "kind": "topic",
        "details": "User asked about Quadro RTX 6000 as an alternative to consumer GPUs. "
        "Assistant explained it has similar VRAM (24GB) but fewer CUDA cores.",
    },
    {"title": "User explicitly requested adding previously shared facts to memory", "kind": "fact"},
]


def graph(client, headers):
    return client.get("/api/graph", headers=headers, params={"scope": "mine"}).json()


def learn(client, name, **found):
    r = client.post("/api/learn", headers=access(name), json=found)
    assert r.status_code == 200, r.text
    return r.json()["changes"]


def test_chat_junk_is_dropped_and_kind_tags_come_out(client):
    person(client, "sam")
    changes = learn(
        client,
        "sam",
        add=[
            *JUNK,
            {"title": "AMD vs NVIDIA (fact): ROCm is Linux first", "kind": "thing"},
        ],
    )
    assert [c["text"] for c in changes if c["action"] == "remembered"] == [
        "AMD vs NVIDIA: ROCm is Linux first"
    ]
    r = learn(client, "sam", add=[{"title": "Prefers dark mode", "kind": "preference"}])
    eid = r[0]["id"]
    assert (
        learn(client, "sam", update=[{"id": eid, "details": "Assistant said dark mode is better."}])
        == []
    )


def test_facts_about_you_hang_off_your_entry(client):
    sam = person(client, "sam")
    learn(
        client,
        "sam",
        add=[
            {"title": "Lives in Redmond, WA", "kind": "fact"},
            {"title": "Sam", "kind": "person", "details": "Goes by Sam."},
            {"title": "Website relaunch", "kind": "project"},
        ],
        links=[{"from": "me", "to": "Website relaunch", "type": "works_on"}],
    )
    g = graph(client, sam)
    you = [e for e in g["entries"] if e["you"]]
    assert len(you) == 1 and you[0]["title"] == "sam" and "Goes by Sam." in you[0]["details"]
    by_id = {e["id"]: e["title"] for e in g["entries"]}
    pairs = {(by_id[lk["from_id"]], lk["type"], by_id[lk["to_id"]]) for lk in g["links"]}
    assert pairs == {
        ("Lives in Redmond, WA", "about", "sam"),
        ("sam", "works_on", "Website relaunch"),
    }
    assert not any(e["title"].lower() in ("me", "user") for e in g["entries"])


def test_chat_can_leave_questions(client):
    sam = person(client, "sam")
    changes = learn(
        client,
        "sam",
        questions=[
            {
                "text": "What do you use the server for?",
                "about": "me",
                "topic": "server",
                "why": "setup",
            }
        ],
    )
    assert changes[0]["action"] == "asked"
    qs = client.get("/api/questions", headers=sam).json()["questions"]
    assert [q["text"] for q in qs] == ["What do you use the server for?"]


def test_gaps_become_questions_and_answers_become_entries(client):
    sam = person(client, "sam")
    learn(
        client,
        "sam",
        add=[
            {"title": "Has a sister named Lauren", "kind": "fact"},
            {"title": "Has two cats named Fen and Scry", "kind": "fact"},
            {"title": "Kim Park", "kind": "person", "details": "Designer"},
        ],
    )
    brain = client.app.state.brain
    kim = next(e for e in brain.db.rows("SELECT * FROM entries") if e["title"] == "Kim Park")
    brain.db.update("entries", kim["id"], {"created_at": kim["created_at"] - 9 * 86400})
    asked = brain.ask_gaps(per_brain=10)
    qs = client.get("/api/questions", headers=sam).json()["questions"]
    texts = {q["text"] for q in qs}
    assert asked == 3 and texts == {
        "Tell me about your sister Lauren.",
        "Tell me about your cats, Fen and Scry.",
        "How do you know Kim Park?",
    }
    assert client.app.state.brain.ask_gaps() == 0
    lauren = next(q for q in qs if "Lauren" in q["text"])
    r = client.post(f"/api/questions/{lauren['id']}/answer", headers=sam, json={"answer": "Older"})
    assert r.status_code == 200, r.text
    g = graph(client, sam)
    by_id = {e["id"]: e for e in g["entries"]}
    assert "Older" in by_id[r.json()["entry"]]["details"]
    assert any(
        lk["type"] == "family_of"
        and by_id[lk["from_id"]]["you"]
        and lk["to_id"] == r.json()["entry"]
        for lk in g["links"]
    )
    fen = next(q for q in qs if "Fen" in q["text"])
    client.post(f"/api/questions/{fen['id']}/skip", headers=sam, json={"mute": True})
    learn(client, "sam", add=[{"title": "Has a dog named Rex", "kind": "fact"}])
    assert client.app.state.brain.ask_gaps() == 0


def test_old_chat_facts_get_linked_once(client):
    sam = person(client, "sam")
    brain = client.app.state.brain
    brain.db.run("DELETE FROM links")
    brain.db.run("UPDATE entries SET self_of = NULL")
    learn(client, "sam", add=[{"title": "Uses Vortex", "kind": "fact"}])
    brain.db.run("DELETE FROM links")
    assert brain.link_loose() == 1 and brain.link_loose() == 0
    g = graph(client, sam)
    assert len(g["links"]) == 1 and g["links"][0]["type"] == "about"


def test_related_not_duplicates(client):
    sam = person(client, "sam")
    ids = {}
    for title in ("Tasks", "Tasks revamp"):
        ids[title] = client.post(
            "/api/entries", headers=sam, json={"title": title, "kind": "project"}
        ).json()["id"]
    assert len(client.get("/api/duplicates", headers=sam).json()) == 1
    bad = client.post(
        "/api/duplicates/relate",
        headers=sam,
        json={"a": ids["Tasks revamp"], "b": ids["Tasks"], "type": "manages"},
    )
    assert bad.status_code == 400
    r = client.post(
        "/api/duplicates/relate",
        headers=sam,
        json={"a": ids["Tasks revamp"], "b": ids["Tasks"], "type": "part_of"},
    )
    assert r.status_code == 201, r.text
    assert r.json()["type"] == "part_of" and r.json()["from_id"] == ids["Tasks revamp"]
    assert client.get("/api/duplicates", headers=sam).json() == []


def test_analyzer_round_makes_your_entry(client):
    sam = person(client, "sam")
    client.post("/api/entries", headers=sam, json={"title": "Notes", "kind": "fact"})
    asyncio.run(client.app.state.analyzer.round())
    assert [e["title"] for e in graph(client, sam)["entries"] if e["you"]] == ["sam"]
