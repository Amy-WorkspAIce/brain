"""What Brain learns from Tasks: projects, epics and who works on what.

Only projects. Lists (Groceries, Errands, someone's own to-dos) aren't knowledge: their items
aren't work anyone "works on", so Brain skips them, and a list Brain learned as a project before
goes on the next pass, unless someone changed that entry by hand.

Read straight from Tasks' API with Brain's Tasks key (no AI: it's exact and cheap), then
written into the brain of each person who can see the project in Tasks: its owner and the
people it's shared with. A project shared with everyone goes to shared knowledge, public.
Each pass replaces what the last one wrote (``Brain.sync``), so nothing piles up.
"""

import logging
from collections import defaultdict

import httpx

from app import people
from app.brain import OWNER, SHARED, Brain

log = logging.getLogger(__name__)

SOURCE = {"app": "tasks", "id": "tasks", "label": "Tasks"}
EVERYONE = "*"
PER_PERSON = 8
DUE_SOON = 5


class TasksReader:
    def __init__(self, brain: Brain, url: str, key: str, http, people_names=lambda: set()):
        self.brain = brain
        self.url = url.rstrip("/")
        self.key = key
        self.http = http
        self.people_names = people_names

    async def get(self, path: str, **params):
        resp = await self.http().get(
            f"{self.url}{path}",
            params=params,
            headers={"Authorization": f"Bearer {self.key}"},
            timeout=20,
        )
        resp.raise_for_status()
        return resp.json()

    def brain_of(self, username: str | None) -> str:
        """The Brain owner for a Tasks username (the install's owner, or no owner: ``@owner``)."""
        if not username:
            return OWNER
        owner = self.brain.owner_name()
        if owner and owner.lower() == username.lower():
            return OWNER
        return username

    async def read(self) -> dict[str, tuple[list[dict], list]]:
        """What each brain should hold from Tasks: {owner: (entries, links)}."""
        try:
            users = await self.get("/api/users")
            names = {u["username"]: u.get("name") or u["username"] for u in users}
            bots = {names[u["username"]] for u in users if u.get("role") == "bot"}
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            names, bots = {}, set()
        brains: dict[str, tuple[list[dict], list]] = defaultdict(lambda: ([], []))
        work: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        who_of: dict[str, str] = {}
        for p in await self.get("/api/projects"):
            if p.get("archived_at") or is_list(p):
                continue
            shares = await self.get(f"/api/shares/project/{p['key']}")
            readers = {self.brain_of(shares.get("owner") or p.get("owner"))}
            for s in shares.get("shares") or []:
                readers.add(SHARED if s["username"] == EVERYONE else self.brain_of(s["username"]))
            tasks = [
                t
                for t in await self.get("/api/tasks", project=p["key"], limit=1000)
                if not t.get("deleted_at")
            ]
            entries, links, workers = self.project(p, tasks, names, bots)
            who_of |= {names.get(u, u): u for u in self.assignees(tasks)}
            for owner in readers:
                brains[owner][0].extend(entries)
                brains[owner][1].extend(links)
                for person, lines in workers.items():
                    work[owner][person].extend(lines)
        for owner, who in work.items():
            entries = brains[owner][0]
            for person, lines in who.items():
                shown = lines[:PER_PERSON]
                more = f" (+{len(lines) - len(shown)} more)" if len(lines) > len(shown) else ""
                details = "Working on, in Tasks: " + "; ".join(shown) + more
                you = (
                    person in who_of and owner != SHARED and self.brain_of(who_of[person]) == owner
                )
                kind = "bot" if person in bots or people.is_bot(person) else "person"
                entries.append({"title": person, "kind": kind, "details": details,
                                "self": you and kind == "person"})  # fmt: skip
        return dict(brains)

    @staticmethod
    def assignees(tasks: list[dict]) -> set[str]:
        return {
            (t.get("assignee") or "").strip()
            for t in tasks
            if (t.get("assignee") or "").strip() not in ("", "me")
        }

    def project(self, p: dict, tasks: list[dict], names: dict[str, str], bots=frozenset()):
        """A project's entry, its epics, and who works on what in it. Bots and service
        accounts are "bot" entries, not people (AMY-253)."""
        category = {s["id"]: s.get("category") for s in p.get("statuses") or []}
        status_name = {s["id"]: s.get("name") or s["id"] for s in p.get("statuses") or []}
        is_open = [
            t for t in tasks if category.get(t.get("status")) != "done" and not t.get("done_at")
        ]
        doing = [t for t in is_open if category.get(t.get("status")) == "doing"]
        due = sorted((t for t in is_open if t.get("due")), key=lambda t: t["due"])[:DUE_SOON]
        title = p.get("name") or p["key"]
        lines = [(p.get("description") or "").strip()]
        lines.append(f"Tasks project {p['key']}: {len(is_open)} open, {len(doing)} in progress.")
        if due:
            lines.append(
                "Due next: " + "; ".join(f"{t['key']} {t['title']} ({t['due']})" for t in due)
            )
        entries = [{"title": title, "kind": "project", "details": "\n".join(x for x in lines if x)}]
        links: list = []
        for epic in (t for t in is_open if t.get("type") == "epic"):
            children = [t for t in is_open if t.get("parent_id") == epic["id"]]
            state = status_name.get(epic["status"], epic["status"])
            details = (
                f"Epic {epic['key']} in {title}, {state}; {len(children)} open tasks under it."
            )
            entries.append({"title": epic["title"], "kind": "project", "details": details})
            links.append(((epic["title"], "project"), (title, "project"), "part_of"))
        people: dict[str, list[str]] = defaultdict(list)
        for t in is_open:
            who = (t.get("assignee") or "").strip()
            if not who or who == "me":
                continue
            person = names.get(who, who)
            people[person].append(
                f"{t['key']} {t['title']} [{status_name.get(t['status'], t['status'])}]"
            )
        for person in people:
            kind = "bot" if person in bots or is_bot_name(person) else "person"
            links.append(((person, kind), (title, "project"), "works_on"))
        return entries, links, people

    async def sync(self) -> dict:
        """Read Tasks and update every brain that can see a project. Returns totals."""
        totals = {"added": 0, "changed": 0, "removed": 0, "brains": 0}
        wanted = await self.read()
        owners = set(wanted) | {
            r["owner"]
            for r in self.brain.db.rows(
                "SELECT DISTINCT owner FROM entries WHERE source_app = ?", (SOURCE["app"],)
            )
        }
        for owner in owners:
            if owner != SHARED and not self.brain.settings(owner).get("auto_analyze", True):
                continue
            entries, links = wanted.get(owner, ([], []))
            result = self.brain.sync(
                owner,
                SOURCE,
                dedupe(entries),
                links,
                visibility="public" if owner == SHARED else "private",
            )
            totals["brains"] += 1
            for k in ("added", "changed", "removed"):
                totals[k] += result[k]
        return totals


def is_bot_name(name: str) -> bool:
    return people.is_bot(name)


def is_list(p: dict) -> bool:
    """A Tasks list rather than a project; older Tasks (before lists) only had personal ones."""
    if p.get("kind"):
        return p["kind"] == "list"
    return bool(p.get("personal")) or (p.get("key") == "ME" and not p.get("owner"))


def dedupe(entries: list[dict]) -> list[dict]:
    """One entry per (title, kind); a project seen twice keeps the first details."""
    seen: dict[tuple[str, str], dict] = {}
    for e in entries:
        seen.setdefault((e["title"].lower(), e["kind"]), e)
    return list(seen.values())
