"""Auto-analyze: Brain reads what changed in the other apps and fills itself in.

Every ``analyze_minutes`` it asks each connected app (Docs, Sheets, Slides, Tasks) for its
recently changed files, reads the ones it hasn't seen at that version as text
(``GET /api/files/{id}/text``), and asks the AI Platform for the people, projects, facts and
relationships in them, plus a few questions worth asking. They go, private, into the brain of
the person who made the change (the install's owner for changes by the app's key or Amy),
unless that person turned Auto-analyze off; with Ask before adding on, they wait as proposals.

A file read again replaces what it said last time; files that are gone get their entries
flagged (AMY-149, checked ``CHECK_PER_ROUND`` files at a time). Each round also embeds new and
changed entries for search by meaning (AMY-141).
"""

import asyncio
import json
import logging
import re
import time

import httpx
from amy_common.ai import AIClient, AIError
from amy_common.identity import SERVICE, Actor, _actor

from app.brain import OWNER, Brain, BrainError, as_amy
from app.context_source import ContextReader
from app.photos_source import PhotosReader
from app.tasks_source import TasksReader

log = logging.getLogger(__name__)

MAX_TEXT = 12000
CHECK_PER_ROUND = 30
PROMPT = """You read a document from someone's workplace apps and pull out what is worth
remembering about their work and life: people, projects, organizations, places, events,
decisions, facts, preferences and how-tos, and how they relate.

Answer with JSON only:
{"entries": [{"title": "...", "kind": "person|character|project|organization|place|event|decision|fact|preference|howto|topic|thing", "details": "one or two sentences"}],
 "links": [{"from": "<entry title>", "to": "<entry title>", "type": "works_on|works_at|manages|member_of|leads|part_of|depends_on|decided_in|located_in|knows|family_of|related", "details": ""}],
 "questions": [{"text": "...", "about": "<entry title, or me>", "topic": "one or two words", "why": "what the answer would add", "weight": 1}]}

People: "person" is only a real human the text names as a real person. Fictional characters
(in a story, a game, a design) are "character"; milestones and versions ("M3"), code names,
modules, functions, products, projects and bots are never people. Write names exactly as the
text does: never guess or complete a surname, and never turn a username into a full name. The
person whose document this is, {who}, is "me": call them "me", never by a name you made up.

Rules: only what the text says or clearly implies; titles are names ("Sam Lee", "Website
relaunch"), not sentences; at most 15 entries and 15 links; skip trivia, secrets, passwords and
anything sensitive about health, religion, politics or sexuality; if nothing is worth
remembering, answer {"entries": [], "links": [], "questions": []}.

Questions are rare: usually there are none. Ask at most one, and only about a gap in the
person's own world that only they can fill, whose answer Brain would keep: who someone is to
them, what one of their projects is for or who is on it, a preference, a missing relationship.
Name the entry it is about in "about". Never ask about what the person is doing or asking for
right now ("Are you looking to ...?", "Do you want ...?"), about someone the text only mentions,
or about characters, bots or code names. Write "why" for the person, in one short sentence
("Lauren comes up in your notes with no relation yet"), never your own reasoning. Never ask
what the text itself answers, general
knowledge, how-to or how something works, definitions, or open questions and decisions that
belong to a project's team ("Is there a plan to...", "What happens if...", "How does the engine
...")."""


def parse(text: str) -> dict:
    text = re.sub(r"```(?:json)?", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise AIError("The model didn't answer with JSON.")
    try:
        data = json.loads(text[start : end + 1])
    except ValueError as exc:
        raise AIError("The model didn't answer with valid JSON.") from exc
    return {
        k: [x for x in data.get(k) or [] if isinstance(x, dict)]
        for k in ("entries", "links", "questions")
    }


class Analyzer:
    def __init__(
        self, brain: Brain, settings, ai: AIClient, http, people_names, meaning=None, directory=None
    ):
        self.brain = brain
        self.directory = directory
        self.photos = PhotosReader(brain, directory) if directory else None
        self.meaning = meaning
        self.settings = settings
        self.ai = ai
        self.http = http
        self.people_names = people_names
        self.status: dict = {
            "last_run": None,
            "read": 0,
            "added": 0,
            "error": None,
            "running": False,
        }

    def asks(self, updated_by: str | None) -> bool:
        """Questions come only from files a person wrote themselves: a bot's or an app's
        documents aren't theirs to answer for (AMY-190)."""
        name = (updated_by or "").strip()
        if name.lower() in ("you", "me"):
            return True
        owner_name = self.brain.owner_name()
        return bool(name) and (
            name in self.people_names() or bool(owner_name and name.lower() == owner_name.lower())
        )

    def owner_for(self, updated_by: str | None) -> str:
        name = (updated_by or "").strip()
        if (
            name
            and name.lower() not in ("you", "amy", "import", "restore", "me")
            and name in self.people_names()
        ):
            return name
        return OWNER

    def act_as(self, owner: str):
        owner_name = self.brain.owner_name()
        if owner == OWNER or (owner_name and owner.lower() == owner_name.lower()):
            return _actor.set(SERVICE)
        return _actor.set(Actor(owner, "member"))

    async def pick_model(self) -> str:
        chosen = self.brain.db.meta("ai_model")
        if chosen:
            return chosen
        models = await self.ai.chat_models()
        if not models:
            raise AIError("The AI Platform has no chat models yet.")
        return models[0].id

    async def changed(self) -> list[tuple[str, str, str, dict]]:
        """(app, url, key, item) for files changed since Brain last read them, newest first."""
        out = []
        for app, (url, key) in self.settings.sources().items():
            try:
                resp = await self.http().get(
                    f"{url}/api/files",
                    params={"recent": 1, "limit": 50},
                    headers={"Authorization": f"Bearer {key}"},
                    timeout=15,
                )
                resp.raise_for_status()
            except httpx.HTTPError as exc:
                log.info("Brain couldn't list %s: %s", app, exc)
                continue
            for item in resp.json().get("items", []):
                stamp = float(item.get("updated_at") or 0)
                seen = self.brain.db.seen(app, item["id"])
                if seen is None or stamp > seen:
                    out.append((app, url, key, item))
        out.sort(key=lambda x: -float(x[3].get("updated_at") or 0))
        return out

    async def read(self, url: str, key: str, item_id: str) -> str:
        resp = await self.http().get(
            f"{url}/api/files/{item_id}/text",
            headers={"Authorization": f"Bearer {key}"},
            timeout=20,
        )
        resp.raise_for_status()
        return str(resp.json().get("text") or "")

    async def extract(self, name: str, text: str, owner: str = OWNER) -> dict:
        model = await self.pick_model()
        user = self.brain.username_of(owner)
        who = f"{self.brain.self_name(owner)} (username {user})" if user else "the owner"
        reply = await self.ai.complete(
            model,
            [
                {"role": "system", "content": PROMPT.replace("{who}", who)},
                {"role": "user", "content": f"Title: {name}\n\n{text[:MAX_TEXT]}"},
            ],
            max_tokens=2500,
            temperature=0.2,
        )
        return parse(reply)

    def apply(
        self, owner: str, found: dict, source: dict, text: str = "", asks: bool = True
    ) -> int:
        token = self.act_as(owner)
        try:
            with as_amy():
                return self._apply(found, source, text, asks)
        finally:
            _actor.reset(token)

    def _apply(self, found: dict, source: dict, text: str = "", asks: bool = True) -> int:
        if not self.brain.settings().get("auto_analyze", True):
            return 0
        added = self.brain.read_file(found, source, asks=asks)
        if not asks:
            return added
        for q in found["questions"][:3]:
            try:
                self.brain.ask(
                    str(q.get("text") or ""),
                    str(q.get("topic") or ""),
                    self.brain.about_ref(str(q.get("about") or "")),
                    why=str(q.get("why") or ""),
                    weight=float(q.get("weight") or 1),
                    source=source,
                    source_text=text,
                )
            except (BrainError, ValueError, TypeError):
                continue
        return added

    async def sync_tasks(self) -> None:
        """Projects, epics and who works on what, straight from Tasks (no AI needed)."""
        self.brain.adopt_edited()
        source = self.settings.sources().get("tasks")
        if source is None:
            return
        reader = TasksReader(self.brain, source[0], source[1], self.http)
        try:
            result = await reader.sync()
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            log.warning("Brain couldn't read Tasks: %s", exc)
            self.status["tasks"] = {"error": str(exc)}
            return
        self.status["tasks"] = result | {"error": None}
        log.info(
            "Brain kept %d brains in step with Tasks: %d added, %d updated, %d removed",
            result["brains"],
            result["added"],
            result["changed"],
            result["removed"],
        )

    async def sync_context(self) -> None:
        """Meetings, games and whatever else apps say about each person's world (AMY-219, 231)."""
        for app, (url, key) in self.settings.context_apps().items():
            reader = ContextReader(
                self.brain, app, url, key, self.http, self.people_names, self.names_of
            )
            try:
                result = await reader.sync()
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                log.warning("Brain couldn't read %s: %s", app, exc)
                self.status[app] = {"error": str(exc)}
                continue
            self.status[app] = result | {"error": None}

    async def names_of(self, usernames: set[str]) -> dict[str, str]:
        """How Directory names suite members, by username."""
        if self.directory is None or not usernames:
            return {}
        found = await self.directory.call(
            "GET", "/api/people", None, params={"u": ",".join(sorted(usernames))}
        )
        people = (found or {}).get("people") or {}
        rows = people.values() if isinstance(people, dict) else people
        return {p["username"]: p["name"] for p in rows if p.get("username") and p.get("name")}

    async def sync_directory(self, owners: set[str] | None = None) -> None:
        """Link person entries to their Directory contacts and move contact details there."""
        if self.directory is None:
            return
        try:
            self.status["directory"] = await self.directory.sync(owners) | {"error": None}
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            log.warning("Brain couldn't sync with Directory: %s", exc)
            self.status["directory"] = {"error": str(exc)}

    async def sync_photos(self, owners: set[str] | None = None, force: bool = False) -> None:
        """Ask about people and albums in each person's Immich photos (AMY-279)."""
        if self.photos is None:
            return
        try:
            self.status["photos"] = await self.photos.round(owners, force) | {"error": None}
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            log.warning("Brain couldn't read Immich photos: %s", exc)
            self.status["photos"] = {"error": str(exc)}

    async def check_gone(self) -> int:
        """Ask each app about files that fed entries; flag the ones that are gone (404)."""
        flagged = 0
        for app, (url, key) in self.settings.sources().items():
            for item_id in self.brain.to_check(app, CHECK_PER_ROUND):
                try:
                    resp = await self.http().get(
                        f"{url}/api/files/{item_id}/text",
                        headers={"Authorization": f"Bearer {key}"},
                        timeout=20,
                    )
                except httpx.HTTPError:
                    break
                if resp.status_code == 404:
                    flagged += self.brain.mark_gone(app, item_id)
                elif resp.status_code < 400:
                    self.brain.mark_checked(app, item_id)
        if flagged:
            log.info("Brain flagged %d entries whose files are gone", flagged)
        return flagged

    async def round(self) -> dict:
        """Sync Tasks, then read up to ``analyze_per_round`` changed files and learn from them."""
        if self.status["running"]:
            return self.status
        self.status["running"] = True
        read = added = 0
        try:
            self.status["retired"] = self.brain.recheck_questions()
            await self.sync_tasks()
            await self.sync_context()
            self.brain.link_loose()
            await self.sync_directory()
            self.status["asked"] = self.brain.ask_gaps()
            await self.sync_photos()
            await self.check_gone()
            if self.meaning is not None:
                self.status["indexed"] = await self.meaning.index()
            if not self.ai.configured or not self.settings.sources():
                self.status["error"] = (
                    None if self.ai.configured else "The AI Platform isn't connected."
                )
                return self.status
            for app, url, key, item in (await self.changed())[: self.settings.analyze_per_round]:
                stamp = float(item.get("updated_at") or 0)
                try:
                    text = await self.read(url, key, item["id"])
                    if len(text.strip()) < 40:
                        log.info("Brain skipped %s %s: almost no text", app, item["id"])
                    else:
                        by = item.get("updated_by")
                        found = await self.extract(item.get("name") or "", text, self.owner_for(by))
                        source = {
                            "app": app,
                            "id": item["id"],
                            "label": item.get("name"),
                            "open": item.get("open"),
                        }
                        by = item.get("updated_by")
                        added += self.apply(
                            self.owner_for(by), found, source, text, asks=self.asks(by)
                        )
                    read += 1
                    self.brain.db.mark_seen(app, item["id"], stamp)
                except httpx.HTTPError as exc:
                    log.info("Brain couldn't read %s %s: %s", app, item.get("id"), exc)
                except AIError as exc:
                    self.status["error"] = str(exc)
                    log.warning("Brain's AI step failed on %s %s: %s", app, item.get("id"), exc)
                    break
            else:
                self.status["error"] = None
        finally:
            self.status |= {"running": False, "last_run": time.time(), "read": read, "added": added}
            log.info(
                "Brain read %d files from %s and added %d entries%s",
                read,
                ", ".join(sorted(self.settings.sources())) or "no apps",
                added,
                f"; stopped: {self.status['error']}" if self.status["error"] else "",
            )
        return self.status

    async def run_forever(self) -> None:
        await asyncio.sleep(60)
        while True:
            try:
                await self.round()
            except Exception:  # noqa: BLE001
                log.exception("Brain's analysis round failed")
                self.status["running"] = False
            await asyncio.sleep(max(60.0, self.settings.analyze_minutes * 60))
