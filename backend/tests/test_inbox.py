"""Brain's questions in the suite's one inbox, answerable there (AMY-261)."""

import asyncio
import json

import httpx
from amy_common.identity import Actor, _actor
from amy_common.notify import Courier

from tests.conftest import SECRET, person


def _ask(client, who, *questions):
    brain = client.app.state.brain
    token = _actor.set(Actor(who, "member"))
    try:
        me = brain.about_ref("me")
        made = [brain.ask(q, topic, me, why="You mentioned them") for q, topic in questions]
        assert all(made)
        return made
    finally:
        _actor.reset(token)


def test_questions_wait_in_the_inbox_and_are_answered_there(client):
    got = []

    def hub(request: httpx.Request) -> httpx.Response:
        got.append(json.loads(request.content))
        return httpx.Response(200, json={"handled": True, "sent": False, "held": "digest"})

    inbox = client.app.state.inbox
    inbox.notices.courier = Courier(
        "brain", SECRET, "http://amy-hub:8480", httpx.MockTransport(hub)
    )
    sam, kim = person(client, "sam"), person(client, "kim")
    _ask(client, "sam", ("Who is Pip?", "pets"), ("Where does your sister live?", "family"))
    assert asyncio.run(inbox.scan()) == 2
    assert asyncio.run(inbox.scan()) == 0
    assert {g["to"] for g in got} == {"sam"} and got[0]["importance"] == "low"
    box = client.get("/api/inbox", headers=sam).json()
    assert box["app"] == "brain" and box["unread"] == 2
    pip = next(n for n in box["notices"] if n["title"] == "Who is Pip?")
    assert pip["kind"] == "question" and [a["id"] for a in pip["actions"]] == ["answer", "skip"]
    assert client.get("/api/inbox", headers=kim).json()["notices"] == []
    r = client.post(f"/api/inbox/{pip['id']}/act", json={"action": "answer", "text": "My cat"},
                    headers=sam)  # fmt: skip
    assert r.status_code == 200 and r.json()["result"] == "answered"
    left = client.get("/api/questions", headers=sam).json()["questions"]
    assert [q["text"] for q in left] == ["Where does your sister live?"]
    other = next(n for n in box["notices"] if n["id"] != pip["id"])
    qid = next(q["id"] for q in left)
    client.post(f"/api/questions/{qid}/skip", json={"mute": False}, headers=sam)
    asyncio.run(inbox.scan())
    assert client.get("/api/inbox", headers=sam).json()["notices"] == []
    assert other["title"] == "Where does your sister live?"
