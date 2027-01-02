"""Entries, relationships and who sees them (AMY-124)."""

from tests.conftest import AUTH, person


def titles(client, headers, **params):
    return [e["title"] for e in client.get("/api/entries", headers=headers, params=params).json()]


def test_private_by_default_public_on_request(client):
    alex = person(client, "alex", "admin")
    sam = person(client, "sam")
    kim = person(client, "kim")
    e = client.post(
        "/api/entries",
        headers=sam,
        json={"title": "Sam Lee", "kind": "person", "details": "Designer"},
    ).json()
    assert e["visibility"] == "private" and e["mine"] and e["owner"] == "sam"
    assert titles(client, kim) == [] and titles(client, alex) == []
    assert client.get(f"/api/entries/{e['id']}", headers=kim).status_code == 404
    r = client.patch(f"/api/entries/{e['id']}", headers=sam, json={"visibility": "public"})
    assert r.json()["visibility"] == "public"
    assert titles(client, kim) == ["Sam Lee"]
    assert (
        client.patch(f"/api/entries/{e['id']}", headers=kim, json={"title": "x"}).status_code == 403
    )
    assert client.delete(f"/api/entries/{e['id']}", headers=alex).status_code == 403
    assert titles(client, kim, scope="mine") == [] and titles(client, kim, scope="people") == [
        "Sam Lee"
    ]


def test_shared_knowledge(client):
    alex = person(client, "alex", "admin")
    sam = person(client, "sam")
    body = {"title": "Deploy bot", "kind": "thing", "details": "Token in vault X", "shared": True}
    assert client.post("/api/entries", headers=sam, json=body).status_code == 403
    secret = client.post("/api/entries", headers=alex, json=body).json()
    assert secret["owner"] == "" and secret["shared"] and secret["visibility"] == "private"
    open_ = client.post(
        "/api/entries", headers=alex, json={**body, "title": "Holidays", "visibility": "public"}
    ).json()
    assert titles(client, sam) == ["Holidays"]
    assert set(titles(client, alex, scope="shared")) == {"Deploy bot", "Holidays"}
    assert client.get(f"/api/entries/{secret['id']}", headers=sam).status_code == 404
    assert (
        client.patch(f"/api/entries/{open_['id']}", headers=sam, json={"details": "x"}).status_code
        == 403
    )


def test_owner_brain_survives_accounts(client):
    before = client.post("/api/entries", headers=AUTH, json={"title": "Old note"}).json()
    assert before["owner"] == "@owner"
    alex = person(client, "alex", "admin")
    assert titles(client, alex, scope="mine") == ["Old note"]
    kim = person(client, "kim", "admin")
    assert titles(client, kim, scope="mine") == []


def test_links_search_and_graph(client):
    sam = person(client, "sam")
    for t, k in (("Sam Lee", "person"), ("Website relaunch", "project"), ("Acme", "organization")):
        client.post("/api/entries", headers=sam, json={"title": t, "kind": k})
    lk = client.post(
        "/api/links",
        headers=sam,
        json={"from": "Sam Lee", "to": "Website relaunch", "type": "works_on", "since": "2026"},
    )
    assert lk.status_code == 201, lk.text
    client.post(
        "/api/links", headers=sam, json={"from": "Sam Lee", "to": "Acme", "type": "works_at"}
    )
    g = client.get("/api/graph", headers=sam).json()
    assert len(g["entries"]) == 3 and len(g["links"]) == 2
    assert any(t["id"] == "works_on" for t in g["types"])
    sam_id = next(e["id"] for e in g["entries"] if e["title"] == "Sam Lee")
    d = client.get(f"/api/entries/{sam_id}", headers=sam).json()
    assert {x["other"]["title"] for x in d["links"]} == {"Website relaunch", "Acme"}
    assert titles(client, sam, q="relau") == ["Website relaunch"]
    assert titles(client, sam, kind="person") == ["Sam Lee"]
    kim = person(client, "kim")
    assert client.get("/api/graph", headers=kim).json()["entries"] == []
    assert client.delete(f"/api/links/{lk.json()['id']}", headers=kim).status_code == 404
    same = client.post(
        "/api/entries",
        headers=sam,
        json={"title": "sam lee", "kind": "person", "details": "Lives in Leeds"},
    ).json()
    assert same["id"] == sam_id and "Leeds" in same["details"]


def test_activity_and_undo(client):
    sam = person(client, "sam")
    e = client.post("/api/entries", headers=sam, json={"title": "Plan"}).json()
    client.patch(f"/api/entries/{e['id']}", headers=sam, json={"details": "v2"})
    client.delete(f"/api/entries/{e['id']}", headers=sam)
    log = client.get("/api/activity", headers=sam).json()
    assert [a["action"] for a in log] == ["forgot", "changed", "added"]
    assert client.post(f"/api/activity/{log[0]['id']}/undo", headers=sam).json()["undone"]
    assert client.get(f"/api/entries/{e['id']}", headers=sam).json()["details"] == "v2"
    assert client.post(f"/api/activity/{log[1]['id']}/undo", headers=sam).status_code == 200
    assert client.get(f"/api/entries/{e['id']}", headers=sam).json()["details"] == ""
    assert client.post(f"/api/activity/{log[1]['id']}/undo", headers=sam).status_code == 400
    kim = person(client, "kim")
    assert client.get("/api/activity", headers=kim).json() == []
    assert client.post(f"/api/activity/{log[2]['id']}/undo", headers=kim).status_code == 404


def test_questions(client):
    sam = person(client, "sam")
    brain = client.app.state.brain
    from amy_common.identity import Actor, _actor

    token = _actor.set(Actor("sam", "member"))
    try:
        me = brain.about_ref("me")
        q = brain.ask("What's your sister's name?", "family", me, why="You mentioned her")
        brain.ask("Who leads the relaunch?", "work", me, weight=3)
        assert brain.ask("What's your sister's name?", "family", me) is None
    finally:
        _actor.reset(token)
    got = client.get("/api/questions", headers=sam).json()
    assert [x["text"] for x in got["questions"]] == [
        "Who leads the relaunch?",
        "What's your sister's name?",
    ]
    r = client.post(f"/api/questions/{q['id']}/skip", headers=sam, json={"mute": True})
    assert r.json() == {"skipped": True, "muted": True}
    assert client.get("/api/questions", headers=sam).json()["muted"] == ["family"]
    token = _actor.set(Actor("sam", "member"))
    try:
        assert brain.ask("Is your sister older?", "family", brain.about_ref("me")) is None
    finally:
        _actor.reset(token)
    other = got["questions"][0]
    r = client.post(f"/api/questions/{other['id']}/answer", headers=sam, json={"answer": "Kim"})
    assert r.json()["answered"]
    assert "Kim" in client.get(f"/api/entries/{r.json()['entry']}", headers=sam).json()["details"]
    assert (
        client.put(
            "/api/topics/muted", headers=sam, json={"topic": "family", "muted": False}
        ).json()
        == []
    )


def test_settings_and_system(client):
    sam = person(client, "sam")
    assert client.get("/api/me/settings", headers=sam).json() == {
        "auto_analyze": True,
        "ask_first": False,
        "map_layout": "grouped",
        "ask_photos": True,
        "photos": {"state": "no_directory", "at": None, "asked": None, "linked": None},
    }
    r = client.put("/api/me/settings", headers=sam, json={"ask_first": True})
    assert r.json()["ask_first"] is True
    r = client.put("/api/me/settings", headers=sam, json={"map_layout": "clustered"})
    assert r.json()["map_layout"] == "clustered" and r.json()["ask_first"] is True
    assert (
        client.put("/api/me/settings", headers=sam, json={"map_layout": "spiral"}).status_code
        == 422
    )
    assert client.get("/api/me/settings", headers=sam).json()["map_layout"] == "clustered"
    s = client.get("/api/system", headers=sam).json()
    assert s["me"] == {"username": "sam", "admin": False} and s["accounts"] and not s["admin"]
    assert client.get("/api/settings", headers=sam).status_code == 403
    assert client.post("/api/analyze", headers=sam).status_code == 403
    assert client.get("/api/settings", headers=AUTH).status_code == 200


def test_my_day_lists_possible_duplicates_amy_236(client):
    assert client.get("/api/my-day", headers=AUTH).json() == {"app": "Brain", "cards": []}
    for title in ("Acme", "Acme Corp", "Bolt"):
        client.post("/api/entries", headers=AUTH, json={"title": title, "kind": "org"})
    [card] = client.get("/api/my-day", headers=AUTH).json()["cards"]
    assert card["id"] == "duplicates" and card["more"] == 0
    [item] = card["items"]
    assert set(item["title"].split(" and ")) == {"Acme", "Acme Corp"}
    assert item["badge"] == "Review" and item["open"] == "/"
