"""Amy's tools work as the person she's helping (AMY-124, AMY-140)."""

from tests.conftest import AUTH, Mcp, access, person


def test_amy_remembers_for_the_person(client):
    person(client, "alex", "admin")
    sam_ui = person(client, "sam")
    sam = Mcp(client, access("sam"))
    kim = Mcp(client, access("kim"))

    text, err = sam.call(
        "remember", title="Website relaunch", kind="project", details="Due in March"
    )
    assert not err and "saved" in text
    text, err = sam.call(
        "remember",
        title="Sam Lee",
        kind="person",
        asked=True,
        links=[{"to": "Website relaunch", "type": "leads"}],
    )
    assert not err and "Not linked" not in text
    assert "Website relaunch" in sam.call("search_brain", query="relaunch")[0]
    assert "Nothing" in kim.call("search_brain", query="relaunch")[0]
    detail = sam.call("read_entry", entry="Sam Lee")[0]
    assert "leads Website relaunch" in detail
    entries = client.get("/api/entries", headers=sam_ui).json()
    assert {e["created_by"] for e in entries} == {"amy"}
    assert all(e["visibility"] == "private" for e in entries)

    text, err = kim.call("read_entry", entry="Sam Lee")
    assert err


def test_private_shared_knowledge_is_for_amy_only(client):
    alex = person(client, "alex", "admin")
    sam_ui = person(client, "sam")
    client.post(
        "/api/entries",
        headers=alex,
        json={
            "title": "Deploy bot",
            "kind": "thing",
            "details": "Runs from the ops runner",
            "shared": True,
        },
    )
    assert client.get("/api/entries", headers=sam_ui).json() == []
    text, _ = Mcp(client, access("sam")).call("search_brain", query="deploy")
    assert "Deploy bot" in text and "don't recite" in text


def test_ask_first_makes_proposals(client):
    sam_ui = person(client, "sam")
    client.put("/api/me/settings", headers=sam_ui, json={"ask_first": True})
    sam = Mcp(client, access("sam"))
    text, _ = sam.call("remember", title="Coffee", kind="preference", details="Oat flat white")
    assert "proposed" in text
    assert client.get("/api/entries", headers=sam_ui).json() == []
    waiting = client.get("/api/entries", headers=sam_ui, params={"status": "proposed"}).json()
    assert [e["title"] for e in waiting] == ["Coffee"]
    client.post(f"/api/entries/{waiting[0]['id']}/accept", headers=sam_ui)
    assert [e["title"] for e in client.get("/api/entries", headers=sam_ui).json()] == ["Coffee"]


def test_learning_off_needs_asking(client):
    sam_ui = person(client, "sam")
    client.put("/api/me/settings", headers=sam_ui, json={"auto_analyze": False})
    sam = Mcp(client, access("sam"))
    assert "Not saved" in sam.call("remember", title="Tea")[0]
    assert "saved" in sam.call("remember", title="Tea", asked=True)[0]


def test_questions_and_forget(client):
    sam_ui = person(client, "sam")
    sam = Mcp(client, access("sam"))
    sam.call("remember", title="Sister", kind="person")
    assert (
        "Questions tab"
        in sam.call("ask_question", question="What's her name?", topic="family", about="Sister")[0]
    )
    q = client.get("/api/questions", headers=sam_ui).json()["questions"][0]
    assert q["about"]
    assert "Forgot" in sam.call("forget_entry", entry="Sister")[0]
    assert client.get("/api/entries", headers=sam_ui).json() == []


def test_the_key_works_in_the_owners_brain(client):
    text, err = Mcp(client, AUTH).call("remember", title="Owner fact")
    assert not err
    alex = person(client, "alex", "admin")
    assert [e["title"] for e in client.get("/api/entries", headers=alex).json()] == ["Owner fact"]
