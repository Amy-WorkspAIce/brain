"""AMY-259: the questions the owner found weird, and why Brain won't ask them again."""

import json

from app import asking
from app.db import now
from tests.conftest import person
from tests.test_questions import as_person

CHAT = {"app": "ai-platform", "id": "c1", "label": "Chat: Hey Amy, do you know how to add cards"}


def test_removing_an_entry_closes_its_questions_and_undo_brings_them_back(client):
    sam = person(client, "sam")
    brain = client.app.state.brain
    with as_person("sam"):
        amanda = brain.add("Amanda", "person", "")
        q = brain.ask("Who is Amanda to you?", "people", amanda["id"])
        brain.not_a_person(amanda["id"])
        assert brain.question(q["id"])["status"] == "skipped"
        assert brain.question(q["id"])["reason"] == "gone"
    act = client.get("/api/activity", headers=sam).json()
    undo = next(a for a in act if a["action"] == "not_person")
    assert client.post(f"/api/activity/{undo['id']}/undo", headers=sam).status_code == 200
    with as_person("sam"):
        assert brain.question(q["id"])["status"] == "open"


def test_forgetting_and_changing_kind_close_questions_too(client):
    person(client, "sam")
    brain = client.app.state.brain
    with as_person("sam"):
        kim = brain.add("Kim", "person", "")
        q = brain.ask("Who is Kim to you?", "people", kim["id"])
        brain.forget(kim["id"])
        assert brain.question(q["id"])["reason"] == "gone"
        ward = brain.add("Ward", "person", "")
        q2 = brain.ask("Who is Ward to you?", "people", ward["id"])
        brain.not_a_person(ward["id"], "thing")
        assert brain.question(q2["id"])["status"] == "skipped"


def test_orphans_left_by_older_versions_are_closed_by_the_recheck(client):
    sam = person(client, "sam")
    brain = client.app.state.brain
    for name in ("Amanda", "Sana", "Pip", "Ward", "Post", "M6"):
        brain.db.insert("questions", {
            "id": name, "owner": "sam", "text": f"How do you know {name}?", "topic": "people",
            "about": f"gone-{name}", "why": f"{name} isn't connected to anything yet.",
            "weight": 1, "status": "open", "answer": None, "created_at": now(), "closed_at": None,
        })  # fmt: skip
    assert brain.recheck_questions() == 6
    assert client.get("/api/questions", headers=sam).json()["questions"] == []


def test_recheck_runs_every_round_not_once(client):
    person(client, "sam")
    brain = client.app.state.brain
    assert brain.recheck_questions() == 0
    brain.db.insert("questions", {
        "id": "late", "owner": "sam", "text": "How do you know Pip?", "topic": "people",
        "about": "missing", "why": "", "weight": 1, "status": "open", "answer": None,
        "created_at": now(), "closed_at": None,
    })  # fmt: skip
    assert brain.recheck_questions() == 1


def test_how_do_you_know_only_for_confirmed_people_after_a_few_days(client):
    person(client, "sam")
    brain = client.app.state.brain
    with as_person("sam"):
        read = brain.add("Sana", "person", "", source={"app": "docs", "id": "d1"}, human=False)
        real = brain.add("Lauren", "person", "")
        brain.add("Claude-Kumiko", "bot", "")
        brain.add("Amanda", "character", "")
        brain.db.update("entries", read["id"], {"created_at": now() - 9 * 86400})
        fresh = [g["text"] for g in brain.gaps("sam")]
        assert "How do you know Lauren?" not in fresh
        brain.db.update("entries", real["id"], {"created_at": now() - 9 * 86400})
        asked = [g["text"] for g in brain.gaps("sam") if g["text"].startswith("How do you know")]
        assert asked == ["How do you know Lauren?"]
        assert brain.ask("How do you know Sana?", "people", read["id"]) is None
        assert brain.declined == "unconfirmed"


def test_a_chat_request_never_becomes_a_question(client):
    person(client, "sam")
    brain = client.app.state.brain
    why = (
        "The user asks about adding cards to a tasks board, which likely refers to the 'Tasks "
        "revamp' project in Amy-WorkspAIce. This question helps clarify if they need help."
    )
    with as_person("sam"):
        me = brain.about_ref("me")
        text = "Are you looking to add cards to the Tasks revamp project?"
        assert brain.ask(text, "tasks", me, why=why, source=CHAT) is None
        assert brain.declined == "momentary"
        assert brain.ask("Do you want me to make a board for it?", "tasks", me) is None
        q = brain.ask("What do you use the server for?", "server", me, why=why, source=CHAT)
        assert q["why"] == ""


def test_the_cats_are_one_question_in_plain_words(client):
    sam = person(client, "sam")
    brain = client.app.state.brain
    with as_person("sam"):
        brain.add("Has two cats named Fen and Scry", "fact", "")
        gaps = [g for g in brain.gaps("sam") if g["topic"] == "pets"]
    assert [g["text"] for g in gaps] == ["Tell me about your cats, Fen and Scry."]
    with as_person("sam"):
        q = brain.ask(gaps[0]["text"], "pets", why=gaps[0]["why"], subject=gaps[0]["subject"])
    got = client.get("/api/questions", headers=sam).json()["questions"][0]
    assert got["from"] == "From “Has two cats named Fen and Scry”"
    r = client.post(f"/api/questions/{q['id']}/answer", headers=sam,
                    json={"answer": "Both are tabbies"}).json()  # fmt: skip
    with as_person("sam"):
        titles = {e["title"] for e in brain.visible("", limit=50)}
    assert {"Fen", "Scry"} <= titles
    assert r


def test_older_one_name_questions_are_regrouped_and_undo_restores_them(client):
    sam = person(client, "sam")
    brain = client.app.state.brain
    for name in ("Scry", "Fen"):
        brain.db.insert("questions", {
            "id": name, "owner": "sam", "text": f"Tell me about {name}, your cat?",
            "topic": "pets", "about": None,
            "why": f"{name} comes up in “Has two cats named Fen and Scry” but has no entry yet.",
            "weight": 1, "status": "open", "answer": None, "created_at": now(), "closed_at": None,
            "subject": json.dumps({"title": name, "kind": "thing", "link": "owns"}),
        })  # fmt: skip
    brain.recheck_questions()
    left = client.get("/api/questions", headers=sam).json()["questions"]
    assert [q["text"] for q in left] == ["Tell me about your cats, Scry and Fen."]
    act = client.get("/api/activity", headers=sam).json()
    tidied = next(a for a in act if a["action"] == "tidied")
    client.post(f"/api/activity/{tidied['id']}/undo", headers=sam)
    texts = sorted(q["text"] for q in client.get("/api/questions", headers=sam).json()["questions"])
    assert texts == ["Tell me about Fen, your cat?", "Tell me about Scry, your cat?"]


def test_every_question_says_where_it_came_from(client):
    sam = person(client, "sam")
    brain = client.app.state.brain
    with as_person("sam"):
        me = brain.about_ref("me")
        brain.ask("What do you use the server for?", "server", me)
        brain.ask("What is the relaunch for?", "work", brain.add("Relaunch", "project", "")["id"],
                  source={"app": "docs", "id": "d2", "label": "Plan"})  # fmt: skip
    froms = {
        q["text"]: q["from"] for q in client.get("/api/questions", headers=sam).json()["questions"]
    }
    assert froms["What do you use the server for?"] == "From what Brain already knows"
    assert froms["What is the relaunch for?"] == "Plan"


def test_merging_a_made_up_name_into_you_drops_the_questions_naming_it(client):
    person(client, "sam")
    brain = client.app.state.brain
    with as_person("sam"):
        you = brain.self_entry()
        alias = brain.add("Alex van der Veen", "person", "")
        q = brain.ask("Who is Alex van der Veen to you?", "people", alias["id"])
        brain.merge(alias["id"], you["id"], also_called=False, keep_details=False)
        assert brain.question(q["id"])["reason"] == "gone"


def test_momentary_phrasings():
    assert asking.momentary("Are you looking to add cards to the Tasks revamp project?")
    assert asking.momentary("Would you like a reminder?")
    assert not asking.momentary("How do you know Lauren?")
    assert not asking.momentary("What do you use the server for?")
