"""What Brain learns from apps that describe a person's world themselves (AMY-219, AMY-231).

One contract, so a new app plugs in by serving one route and Brain needs no code for it:

    GET /api/brain/context        Authorization: Bearer <the app's key>
                                  X-Amy-As: <username>    (whose world; the key alone = owner)
    -> {"entries": [{"ref", "title", "kind", "details"}],
        "people":  [{"ref", "username"} or {"ref", "name"}],
        "links":   [{"from": ref | "self", "to": ref | "self", "type"}]}

- ``entries``: things in the person's world (a meeting, a game they play), each with a ``ref``
  the links use. ``kind`` is one of Brain's kinds; anything else is read as ``thing``.
- ``people``: who those things involve. A suite ``username`` is named as Directory names them
  (or by the username); ``self`` in a link is the person themselves.
- ``links``: Brain's link types (``attends``, ``plays``, ``meets_with``, ``works_on``...).

The app answers only with what that person may see, as they'd see it in the app, and only what
says something about their world: no trivia (a public holiday, a game they never opened), no
one else's private events. Brain checks it again: details are trimmed, text that looks like a
secret is dropped, and at most ``MAX_ENTRIES`` entries are kept. Each pass replaces what the last
one wrote for that app in that brain (``Brain.sync``); entries someone edited stay theirs.
"""

import logging

import httpx

from app.brain import KINDS, OWNER, SENSITIVE, SHARED, Brain
from app.db import LINK_TYPES

log = logging.getLogger(__name__)

PATH = "/api/brain/context"
AS = "X-Amy-As"
LABELS = {"calendar": "Calendar", "games": "Games"}
MAX_ENTRIES = 80
MAX_LINKS = 300
MAX_DETAILS = 2000
LINKS = {t[0] for t in LINK_TYPES}


class ContextReader:
    """Reads ``/api/brain/context`` from one app for every brain that learns on its own."""

    def __init__(self, brain: Brain, app: str, url: str, key: str, http, people=None, names=None):
        self.brain = brain
        self.people = people or (lambda: set())
        self.app = app
        self.url = url.rstrip("/")
        self.key = key
        self.http = http
        self.names = names
        self.source = {"app": app, "id": app, "label": LABELS.get(app, app.title())}

    def owners(self) -> list[str]:
        """Every brain but the shared one: the install's owner and each person with a brain."""
        people = {
            r["owner"]
            for r in self.brain.db.rows("SELECT DISTINCT owner FROM entries")
            if r["owner"] != SHARED
        }
        people |= {u for u in self.people() if u}
        owner = (self.brain.owner_name() or "").lower()
        out = [OWNER] + sorted(p for p in people if p != OWNER and p.lower() != owner)
        return [o for o in out if self.brain.settings(o).get("auto_analyze", True)]

    def username_of(self, owner: str) -> str | None:
        return self.brain.owner_name() if owner == OWNER else owner

    async def fetch(self, owner: str) -> dict | None:
        """The person's context, or None if the app has nothing for them (403/404)."""
        headers = {"Authorization": f"Bearer {self.key}"}
        user = self.username_of(owner)
        if user:
            headers[AS] = user
        resp = await self.http().get(f"{self.url}{PATH}", headers=headers, timeout=20)
        if resp.status_code in (403, 404):
            return None
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else None

    async def named(self, usernames: set[str]) -> dict[str, str]:
        if not usernames or self.names is None:
            return {}
        try:
            return await self.names(usernames)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            log.info("Brain couldn't name people from %s: %s", self.app, exc)
            return {}

    async def shape(self, owner: str, data: dict) -> tuple[list[dict], list]:
        """Brain's entries and links from what the app sent, checked and trimmed."""
        me = (self.username_of(owner) or "").lower()
        you = self.brain.self_name(owner)
        refs: dict[str, tuple[str, str]] = {"self": (you, "person")}
        entries: list[dict] = [{"title": you, "kind": "person", "details": "", "self": True}]
        for e in (data.get("entries") or [])[:MAX_ENTRIES]:
            if not isinstance(e, dict):
                continue
            title = " ".join(str(e.get("title") or "").split())[:200]
            ref = str(e.get("ref") or title)
            details = str(e.get("details") or "").strip()[:MAX_DETAILS]
            if not title or SENSITIVE.search(title):
                continue
            if SENSITIVE.search(details):
                details = ""
            kind = e.get("kind") if e.get("kind") in KINDS else "thing"
            refs[ref] = (title, kind)
            entries.append({"title": title, "kind": kind, "details": details})
        people = [p for p in (data.get("people") or []) if isinstance(p, dict)][:MAX_ENTRIES]
        names = await self.named(
            {str(p["username"]) for p in people if p.get("username") and not p.get("name")}
        )
        for p in people:
            user = str(p.get("username") or "")
            ref = str(p.get("ref") or user)
            if user and user.lower() == me:
                refs[ref] = refs["self"]
                continue
            title = " ".join(str(p.get("name") or names.get(user) or user).split())[:200]
            if not title or SENSITIVE.search(title):
                continue
            refs[ref] = (title, "person")
            entries.append({"title": title, "kind": "person", "details": ""})
        links = []
        for lk in (data.get("links") or [])[:MAX_LINKS]:
            if not isinstance(lk, dict):
                continue
            a, b = refs.get(str(lk.get("from"))), refs.get(str(lk.get("to")))
            if a is None or b is None or a == b:
                continue
            links.append((a, b, lk.get("type") if lk.get("type") in LINKS else "related"))
        return entries, links

    async def sync(self) -> dict:
        """Read the app for every brain and keep each in step. Returns totals."""
        totals = {"added": 0, "changed": 0, "removed": 0, "brains": 0}
        for owner in self.owners():
            data = await self.fetch(owner)
            entries, links = await self.shape(owner, data) if data is not None else ([], [])
            if len(entries) <= 1 and not self.brain.db.one(
                "SELECT 1 FROM entries WHERE owner = ? AND source_app = ? LIMIT 1",
                (owner, self.app),
            ):
                continue
            result = self.brain.sync(owner, self.source, entries, links)
            totals["brains"] += 1
            for k in ("added", "changed", "removed"):
                totals[k] += result[k]
        return totals
