"""Brain 0.7: questions only the person can answer, that add to what Brain knows (AMY-190)."""

import asyncio
import json
from contextlib import contextmanager

import pytest
from amy_common.identity import Actor, _actor

from app import asking
from app.db import now
from tests.conftest import person
from tests.test_analyze import wired  # noqa: F401

FROM_DOCS = [
    "Why is Storybook's core kept free of Bevy dependencies?",
    "What happens to Bunker's JSON format at M10?",
    "Can time ranges wrap around midnight in conditions?",
    "What is the difference between a shared borrow and an exclusive borrow?",
    "How do I handle errors in Rust without using exceptions?",
    "How do I run a specific test in the Storybook codebase?",
    "Is there a plan to allow users to write mods without touching Rust code?",
    "What is the timeline for potentially opening the source code?",
    "How does the Drama Director decide which storylets to show?",
    "What specific Rust crates make up the core world simulation?",
    "Are there any upcoming decisions or pending ADRs for the Storybook Engine?",
    "When will the conversion from Bunker's JSON to Folio be completed?",
    "How can we ensure the AI-generated content remains consistent with the author's intent?",
    "Should we prioritize local or hosted providers for different stages of development?",
    "What is the current status of the Bunker port plan?",
]
WORTH_ASKING = [
    "Tell me about Lauren, your sister?",
    "How do you know Sam Lee?",
    "Who else works on the website relaunch with you?",
    "What is the relaunch for?",
    "When is Lauren's birthday?",
    "What do you use the server for?",
]


@contextmanager
def as_person(name: str):
    token = _actor.set(Actor(name, "member"))
    try:
        yield
    finally:
        _actor.reset(token)


@pytest.mark.parametrize("text", FROM_DOCS)
def test_how_to_and_team_questions_are_turned_down(text):
    assert asking.general(text)


@pytest.mark.parametrize("text", WORTH_ASKING)
def test_questions_about_their_world_pass(text):
    assert not asking.general(text)


def test_near_duplicates_are_found():
    assert asking.similar(
        "How can I adjust the tension curve to make a story more dramatic?",
        "How can I adjust the tension curve to match my desired dramatic tone?",
    )
    assert not asking.similar("Tell me about Lauren, your sister?", "Tell me about Fen, your cat?")


def test_the_source_already_answering_it():
    doc = (
        "Storybook keeps its core free of Bevy. The core is free of Bevy dependencies so it can "
        "be tested on its own. Time ranges can wrap around midnight in conditions."
    )
    assert asking.answered_in("Can time ranges wrap around midnight in conditions?", doc)
    assert not asking.answered_in("Who else works on Storybook with you?", doc)


def test_a_question_must_name_what_it_is_about(client):
    person(client, "sam")
    brain = client.app.state.brain
    with as_person("sam"):
        assert brain.ask("Who leads the relaunch?", "work") is None
        assert brain.declined == "no_about"
        decision = brain.add("Use Bevy", "decision", "")
        assert brain.ask("Who decided this?", "work", decision["id"]) is None
        assert brain.declined == "not_yours"
        project = brain.add("Website relaunch", "project", "")
        assert brain.ask("What is the relaunch for?", "work", project["id"])
        assert brain.ask("What is the relaunch meant to achieve?", "work", project["id"]) is None
        assert brain.declined == "duplicate"


def test_budget_per_brain_and_per_source(client):
    person(client, "sam")
    brain = client.app.state.brain
    src = {"app": "docs", "id": "d1", "label": "Plan"}
    with as_person("sam"):
        me = brain.about_ref("me")
        people = [brain.add(f"Person{i}", "person", "")["id"] for i in range(12)]
        assert brain.ask("How do you know Person0?", "people", people[0], source=src)
        assert brain.ask("How do you know Person1?", "people", people[1], source=src) is None
        assert brain.declined == "budget"
        for i in range(1, 12):
            brain.ask(f"How do you know Person{i}?", f"t{i}", people[i])
        assert len(brain.questions()) == asking.MAX_OPEN
        assert brain.ask("What do you use the server for?", "server", me) is None
        assert brain.declined == "budget"


def test_not_for_me_stops_questions_about_it_and_from_where_it_came(client):
    sam = person(client, "sam")
    brain = client.app.state.brain
    src = {"app": "docs", "id": "d9", "label": "Engine notes", "open": "/d/d9"}
    with as_person("sam"):
        p = brain.add("Kim", "person", "")
        q = brain.ask("How do you know Kim?", "people", p["id"], source=src)
    got = client.get("/api/questions", headers=sam).json()["questions"][0]
    assert got["source"] == src
    r = client.post(f"/api/questions/{q['id']}/skip", headers=sam, json={"not_for_me": True})
    assert r.status_code == 200
    with as_person("sam"):
        assert brain.ask("Who is Kim to you?", "family", p["id"]) is None
        assert brain.declined == "muted"
        other = brain.add("Ana", "person", "")
        assert brain.ask("How do you know Ana?", "people", other["id"], source=src) is None
        assert brain.declined == "muted"
    skipped = client.get("/api/questions?status=skipped", headers=sam).json()["questions"]
    assert skipped[0]["reason_text"] == asking.REASONS["not_for_me"]
    muted = client.get("/api/questions", headers=sam).json()["muted_sources"]
    assert {m["kind"] for m in muted} == {"entry", "source"}
    r = client.put("/api/sources/muted", headers=sam, json={"kind": "entry", "ref": p["id"]})
    assert [m["kind"] for m in r.json()] == ["source"]


def test_skip_everything_from_one_file(client):
    sam = person(client, "sam")
    brain = client.app.state.brain
    with as_person("sam"):
        a, b = brain.add("Kim", "person", ""), brain.add("Ana", "person", "")
        q = brain.ask("How do you know Kim?", "people", a["id"], source={"app": "docs", "id": "x"})
        brain.ask("How do you know Ana?", "people", b["id"], source={"app": "docs", "id": "y"})
    r = client.post(f"/api/questions/{q['id']}/skip-source", headers=sam)
    assert r.json() == {"skipped": 1}
    assert [x["text"] for x in client.get("/api/questions", headers=sam).json()["questions"]] == [
        "How do you know Ana?"
    ]


def test_old_questions_expire(client):
    person(client, "sam")
    brain = client.app.state.brain
    with as_person("sam"):
        q = brain.ask("What do you use the server for?", "server", brain.about_ref("me"))
        brain.db.update("questions", q["id"], {"created_at": now() - 31 * 86400})
        assert brain.expire_questions() == 1
        assert brain.question(q["id"])["reason"] == "expired"


def test_existing_questions_are_rechecked_once_and_can_be_brought_back(client):
    sam = person(client, "sam")
    brain = client.app.state.brain
    db = brain.db
    for i, text in enumerate(FROM_DOCS + [FROM_DOCS[0]]):
        db.insert("questions", {"id": f"d{i}", "owner": "sam", "text": text, "topic": "x",
                                "about": None, "why": "", "weight": 1, "status": "open",
                                "answer": None, "created_at": now(), "closed_at": None})  # fmt: skip
    db.insert("questions", {
        "id": "lauren", "owner": "sam", "text": "Tell me about Lauren, your sister?",
        "topic": "family", "about": None, "why": "", "weight": 1, "status": "open",
        "answer": None, "created_at": now(), "closed_at": None,
        "subject": json.dumps({"title": "Lauren", "kind": "person", "link": "family_of"}),
    })  # fmt: skip
    assert brain.recheck_questions() == len(FROM_DOCS) + 1
    left = client.get("/api/questions", headers=sam).json()["questions"]
    assert [q["text"] for q in left] == ["Tell me about Lauren, your sister?"]
    act = client.get("/api/activity", headers=sam).json()
    tidied = next(a for a in act if a["action"] == "tidied")
    assert client.post(f"/api/activity/{tidied['id']}/undo", headers=sam).status_code == 200
    assert len(client.get("/api/questions", headers=sam).json()["questions"]) == len(FROM_DOCS) + 2


def test_no_gap_question_about_the_owner_themselves(client):
    person(client, "sam")
    brain = client.app.state.brain
    with as_person("sam"):
        brain.add("sam", "person", "Leads the relaunch")
        assert not [g for g in brain.gaps("sam") if "sam" in g["text"].lower()]


def test_a_bots_document_teaches_brain_but_asks_nothing(wired, monkeypatch):  # noqa: F811
    from amy_common.ai import AIClient

    from tests.test_analyze import FOUND

    client, _ = wired

    async def complete(self, model, messages, **options):
        return json.dumps(FOUND)

    monkeypatch.setattr(AIClient, "complete", complete)
    analyzer = client.app.state.analyzer
    assert not analyzer.asks("Claude-Storybook")
    assert analyzer.asks("you")
    sam = person(client, "sam")
    assert analyzer.asks("sam")
    asyncio.run(analyzer.round())
    texts = {q["text"] for q in client.get("/api/questions", headers=sam).json()["questions"]}
    assert texts == {"Who designs the new site?", "Is Sam Lee a real person you know?"}
