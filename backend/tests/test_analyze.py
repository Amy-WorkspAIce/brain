"""Auto-analyze reads the other apps and files what it finds in the right person's brain."""

import asyncio
import json

import httpx
import pytest
from amy_common.ai import AIClient
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import SECRET, person

FOUND = {
    "entries": [
        {"title": "Website relaunch", "kind": "project", "details": "Due March"},
        {"title": "Sam Lee", "kind": "person", "details": "Leads it"},
    ],
    "links": [{"from": "Sam Lee", "to": "Website relaunch", "type": "leads"}],
    "questions": [
        {
            "text": "Who designs the new site?",
            "about": "Website relaunch",
            "topic": "relaunch",
            "weight": 2,
        }
    ],
}


def apps(handler_calls: list):
    def handler(request: httpx.Request) -> httpx.Response:
        handler_calls.append(str(request.url))
        path = request.url.path
        if path == "/api/files":
            return httpx.Response(
                200,
                json={
                    "app": "Docs",
                    "items": [
                        {
                            "id": "d1",
                            "name": "Relaunch plan",
                            "updated_at": 100,
                            "updated_by": "sam",
                            "open": "/d/d1",
                        },
                        {
                            "id": "d2",
                            "name": "Tiny",
                            "updated_at": 90,
                            "updated_by": "you",
                            "open": "/d/d2",
                        },
                    ],
                    "folders": [],
                },
            )
        if path == "/api/files/d1/text":
            return httpx.Response(
                200,
                json={
                    "id": "d1",
                    "name": "Relaunch plan",
                    "text": "Sam Lee leads the website relaunch, due in March. " * 3,
                },
            )
        if path == "/api/files/d2/text":
            return httpx.Response(200, json={"id": "d2", "name": "Tiny", "text": "hi"})
        if path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "qwen", "capability": "chat"}]})
        if path == "/v1/chat/completions":
            body = {
                "choices": [{"message": {"content": json.dumps(FOUND)}, "finish_reason": "stop"}]
            }
            return httpx.Response(200, json=body)
        return httpx.Response(404)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.fixture
def wired(tmp_path):
    calls: list = []
    settings = Settings(
        data_dir=tmp_path,
        api_key="test-key",
        hub_secret=SECRET,
        static_dir=tmp_path / "none",
        ai_url="http://ai",
        ai_key="k",
        docs_url="http://docs",
        docs_key="dk",
    )
    app = create_app(settings, http=apps(calls), analyze=False)
    with TestClient(app) as c:
        yield c, calls


def test_analysis_fills_the_editors_brain(wired, monkeypatch):
    client, calls = wired

    async def complete(self, model, messages, **options):
        return json.dumps(FOUND)

    monkeypatch.setattr(AIClient, "complete", complete)
    sam = person(client, "sam")
    status = asyncio.run(client.app.state.analyzer.round())
    assert status["read"] == 2 and status["added"] == 1 and status["error"] is None
    got = client.get("/api/entries", headers=sam).json()
    assert {e["title"] for e in got} == {"Website relaunch"}
    assert all(e["source_app"] == "docs" and e["visibility"] == "private" for e in got)
    asked = {q["text"]: q for q in client.get("/api/questions", headers=sam).json()["questions"]}
    assert set(asked) == {"Who designs the new site?", "Is Sam Lee a real person you know?"}
    client.post(f"/api/questions/{asked['Is Sam Lee a real person you know?']['id']}/answer",
                headers=sam, json={"answer": "Yes"})  # fmt: skip
    sam_lee = next(
        e for e in client.get("/api/entries", headers=sam).json() if e["title"] == "Sam Lee"
    )
    assert sam_lee["kind"] == "person" and sam_lee["human"]
    before = len(calls)
    again = asyncio.run(client.app.state.analyzer.round())
    assert again["read"] == 0 and not any("/chat/completions" in c for c in calls[before:])


def test_analysis_respects_auto_analyze_off(wired, monkeypatch):
    client, _ = wired

    async def complete(self, model, messages, **options):
        return json.dumps(FOUND)

    monkeypatch.setattr(AIClient, "complete", complete)
    sam = person(client, "sam")
    client.put("/api/me/settings", headers=sam, json={"auto_analyze": False})
    status = asyncio.run(client.app.state.analyzer.round())
    assert status["added"] == 0
    assert client.get("/api/entries", headers=sam).json() == []
