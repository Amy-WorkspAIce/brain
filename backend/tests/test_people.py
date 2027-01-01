"""Only real humans are people (AMY-253): names read in documents are questions, not people;
milestones, code words and bots never are; "Not a person", "Real person" and "Mark as a
duplicate of" (into You too) fix what's there, undoably, in Brain and Directory."""

import json

from app import people
from app.brain import OWNER
from app.tasks_source import TasksReader
from tests import test_directory_sync as synced
from tests import test_features as features
from tests.conftest import person
from tests.test_directory_sync import add, sync
from tests.test_features import read

client = features.client
world = features.world
setup = synced.setup

STORYBOOK = {
    "entries": [
        {"title": t, "kind": "person", "details": f"{t} appears in the storybook docs."}
        for t in ("M3", "M4", "Pip", "Post", "Sana", "Alex van der Veen", "Alexjvan",
                  "Alex J. Van", "Claude-Kumiko")
    ] + [{"title": "Storybook engine", "kind": "project", "details": "A game engine."}],
    "links": [{"from": "Alex van der Veen", "to": "Storybook engine", "type": "owns"}],
}  # fmt: skip


def titles(client, headers, kind="person"):
    rows = client.get("/api/entries", headers=headers, params={"kind": kind}).json()
    return sorted(e["title"] for e in rows)


def questions(client, headers):
    return {q["text"]: q for q in client.get("/api/questions", headers=headers).json()["questions"]}


def test_what_is_and_isnt_a_name():
    for bad in ("M3", "M4", "M6", "API", "storybook_sim", "post()", "the build server", "v2"):
        assert not people.looks_like_name(bad), bad
    for good in ("Sam Lee", "Pip", "Alex van der Veen", "Dr. Ana de la Cruz", "Sana"):
        assert people.looks_like_name(good), good
    for bot in ("Claude", "Claude-Kumiko", "Claude-Storybook", "Claude-GGNext", "Copilot"):
        assert people.is_bot(bot), bot
    assert people.is_bot("Rover", role="bot") and not people.is_bot("Claudette")


def test_guesses_at_the_owners_own_name():
    for guess in ("Alexjvan", "Alex J. Van", "Alex van J.", "Alex van"):
        assert people.may_be(guess, "alexjvan", "Alex"), guess
    for guess in ("Alex van der Veen", "Alex van der Zanden", "Alex van Leeuwen", "Alexjvan"):
        assert people.may_be(guess, "alex", "alex", loose=True), guess
        assert not people.may_be(guess, "alex", "alex") or guess == "Alexjvan"
    assert not people.may_be("Lauren", "alex", "alex", loose=True)
    assert not people.may_be("alex", "alex", "alex", loose=True)
    assert people.said_yes("Yes, a friend from school") is True
    assert people.said_yes("No, it's a character") is False
    assert people.said_yes("My cousin") is None


def test_a_document_never_makes_up_people(client):
    alexjvan = person(client, "alexjvan", "admin")
    read(client, "alexjvan", STORYBOOK)
    assert titles(client, alexjvan) == ["alexjvan"]
    asked = questions(client, alexjvan)
    assert set(asked) == {f"Is {t} a real person you know?" for t in ("Pip", "Post", "Sana")}
    you = client.get("/api/entries", headers=alexjvan, params={"kind": "person"}).json()[0]
    shown = client.get(f"/api/entries/{you['id']}", headers=alexjvan).json()
    assert [lk["other"]["title"] for lk in shown["links"]] == ["Storybook engine"]
    assert "Veen" not in shown["details"]

    client.post(f"/api/questions/{asked['Is Pip a real person you know?']['id']}/answer",
                headers=alexjvan, json={"answer": "No, Pip is a character in the story"})  # fmt: skip
    client.post(f"/api/questions/{asked['Is Sana a real person you know?']['id']}/answer",
                headers=alexjvan, json={"answer": "Yes, my colleague"})  # fmt: skip
    assert titles(client, alexjvan) == ["Sana", "alexjvan"]
    sana = next(e for e in client.get("/api/entries", headers=alexjvan).json()
                if e["title"] == "Sana")  # fmt: skip
    assert sana["human"] == 1 and "storybook docs" in sana["details"]

    read(client, "alexjvan", {"entries": [{"title": "Pip", "kind": "person", "details": "x"}]})
    assert "Is Pip a real person you know?" not in {
        q["text"]
        for q in client.get("/api/questions", headers=alexjvan).json()["questions"]
        if q["status"] == "open"
    }


def test_not_a_person_and_real_person_are_undoable(client):
    alex = person(client, "alex", "admin")
    brain = client.app.state.brain
    e = brain.add("Ward", "person", "A ward in the game.", source={"app": "docs"})
    assert e["human"] == 0
    review = client.get("/api/people/review", headers=alex).json()
    assert [(r["title"], r["suggest"]) for r in review] == [("Ward", "unconfirmed")]

    r = client.post(
        f"/api/entries/{e['id']}/not-a-person", headers=alex, json={"kind": "character"}
    )
    assert r.status_code == 200 and r.json()["entry"]["kind"] == "character"
    assert titles(client, alex) == ["alex"] and titles(client, alex, "character") == ["Ward"]
    last = client.get("/api/activity", headers=alex).json()[0]
    assert last["summary"] == "“Ward” isn't a person: now a character"
    client.post(f"/api/activity/{last['id']}/undo", headers=alex)
    assert titles(client, alex) == ["Ward", "alex"]

    client.post(f"/api/entries/{e['id']}/real-person", headers=alex)
    assert client.get("/api/people/review", headers=alex).json() == []
    client.post(f"/api/entries/{e['id']}/not-a-person", headers=alex, json={})
    assert titles(client, alex) == ["alex"] and titles(client, alex, "character") == []
    r = client.post(f"/api/entries/{client.app.state.brain.self_entry(OWNER)['id']}/not-a-person",
                    headers=alex, json={})  # fmt: skip
    assert r.status_code == 400


def test_mark_as_duplicate_of_you_drops_made_up_names_and_facts(client):
    alex = person(client, "alex", "admin")
    brain = client.app.state.brain
    guess = brain.add("Alex van der Veen", "person", "Lives in Utrecht.", source={"app": "docs"})
    lauren = brain.add("Lauren", "person", "Friend.")
    review = {r["title"]: r for r in client.get("/api/people/review", headers=alex).json()}
    assert review["Alex van der Veen"]["suggest"] == "you" and "Lauren" not in review
    dupes = client.get("/api/duplicates", headers=alex).json()
    assert any(d.get("why") == "may be you" for d in dupes)

    r = client.post(f"/api/entries/{guess['id']}/merge", headers=alex,
                    json={"into": "me", "keep_details": False})  # fmt: skip
    assert r.status_code == 200, r.text
    you = r.json()
    assert you["you"] and "Veen" not in you["details"] and "Utrecht" not in you["details"]
    assert titles(client, alex) == ["Lauren", "alex"]
    assert client.get(f"/api/entries/{lauren['id']}", headers=alex).status_code == 200


def test_tasks_bots_are_accounts_not_people(client):
    brain = client.app.state.brain
    reader = TasksReader(brain, "http://tasks", "k", lambda: None)
    p = {"id": "p1", "name": "Storybook", "key": "SB"}
    tasks = [{"key": "SB-1", "assignee": "Claude-Storybook", "title": "Build", "status": "todo"},
             {"key": "SB-2", "assignee": "Claude", "title": "Plan", "status": "todo"},
             {"key": "SB-3", "assignee": "lauren", "title": "Art", "status": "todo"}]  # fmt: skip
    entries, links, _ = reader.project(p, tasks, {}, {"Claude-Storybook"})
    kinds = {(a[0], a[1]) for a, _, _ in links}
    assert kinds == {("Claude-Storybook", "bot"), ("Claude", "bot"), ("lauren", "person")}


def test_only_real_people_reach_directory_and_not_a_person_there_comes_back(setup):
    client, fake = setup
    alex = person(client, "alex", "admin")
    brain = client.app.state.brain
    add(client, alex, "Sam Lee")
    guessed = brain.add("Bunker", "person", "", source={"app": "docs", "id": "d1"})
    sync(client)
    assert "Bunker" not in [c["name"] for c in fake.books[""]]

    brain.db.update("entries", guessed["id"], {"human": 1})
    brain.db.run(
        "INSERT INTO entry_sources (entry_id, app, item_id, read_at) VALUES (?, 'docs', 'd1', 0)",
        (guessed["id"],),
    )
    sync(client)
    assert "Bunker" in [c["name"] for c in fake.books[""]]
    bunker = next(c for c in fake.books[""] if c["name"] == "Bunker")

    client.post(f"/api/entries/{guessed['id']}/not-a-person", headers=alex, json={})
    assert ("DELETE", f"/api/contacts/{bunker['id']}", "") in fake.calls
    assert "Bunker" not in [c["name"] for c in fake.books[""]]
    todo = brain.db.one("SELECT * FROM directory_todo WHERE contact_id = ?", (bunker["id"],))
    assert json.loads(todo["payload"]) == {"not_person": True}


def test_directory_removing_a_contact_as_not_a_person_tells_brain(setup):
    client, fake = setup
    alex = person(client, "alex", "admin")
    post = add(client, alex, "Post")
    sync(client)
    c = next(c for c in fake.books[""] if c["name"] == "Post")
    fake.removed[c["id"]] = {"not_person": True, "activity_id": "a-dir"}
    fake.undo_log["a-dir"] = {"book": list(fake.books[""]), "relations": []}
    fake.books[""].remove(c)
    sync(client)
    assert "Post" not in titles(client, alex)
    assert titles(client, alex, "thing") == ["Post"]
    last = next(a for a in client.get("/api/activity", headers=alex).json()
                if a["item_id"] == post["id"] and "isn't a person" in a["summary"])  # fmt: skip
    client.post(f"/api/activity/{last['id']}/undo", headers=alex)
    fake.removed.clear()
    sync(client)
    assert "Post" in titles(client, alex)
    assert ("POST", "/api/activity/a-dir/undo", "") in fake.calls
    assert "Post" in [c["name"] for c in fake.books[""]]


def test_name_parts_are_edited_from_brain_in_directory(setup):
    client, fake = setup
    alex = person(client, "alex", "admin")
    sam = add(client, alex, "Sam Lee")
    sync(client)
    r = client.patch(f"/api/entries/{sam['id']}/contact", headers=alex,
                     json={"names": {"given": "Sam", "family": "Lee", "middle": "J."}})  # fmt: skip
    assert r.status_code == 200, r.text
    c = next(c for c in fake.books[""] if c["name"] == "Sam Lee")
    assert c["names"] == {"given": "Sam", "family": "Lee", "middle": "J."}
    lauren = client.post("/api/entries", headers=alex, json={"title": "Lauren", "kind": "topic"})
    r = client.patch(f"/api/entries/{lauren.json()['id']}/contact", headers=alex, json={})
    assert r.status_code == 409
