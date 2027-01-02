"""Brain asks about the people and albums in a person's own Immich photos (AMY-279).

An admin links Immich once (Admin Dashboard → Linked services); each person connects their own
Immich in Directory with their own API key. Brain never holds an Immich key: it reads through
Directory, as the brain's owner (``X-Amy-As``), so it only ever sees what that person sees.

Every few hours, for each person who has Immich connected and "Ask about people in my photos"
on, Brain looks at the people Immich recognises and asks about a few it doesn't know yet:

- someone Immich has a name for but Brain has no entry for: "Who is Kim? They're in 240 of
  your photos (Lisbon 2024, Christmas 2025)." with their face;
- a face nobody has named that is in many photos: "Who's this? They're in 85 of your photos.";
- an album Brain knows nothing about: "What was “Lisbon 2024”?".

At most a few new photo questions at a time, the ones in the most photos first, each Immich
person or album asked about once (a skip or "Not someone I know" is final). Naming someone
makes or finds a real person in the brain; once Directory has their contact, the contact is
linked to their Immich face, so their photos show there. Questions and faces stay in that
person's own brain.
"""

import base64
import json
import logging
import math
import re
import time

import httpx

from app.brain import OWNER, SHARED, Brain, BrainError, fold_title
from app.directory_source import DirectoryReader

log = logging.getLogger(__name__)

SCAN_HOURS = 6
PER_ROUND = 3
SUMMARIES = 8
NAMED_PHOTOS = 3
FACE_PHOTOS = 20
FACE_ALBUMS = 3
ALBUM_PHOTOS = 20
LINK_DAYS = 14
MAX_FACE = 300_000
SOURCE = {"app": "directory", "id": "immich", "label": "Your photos in Immich"}
PLAIN_ALBUM = re.compile(
    r"^(?:untitled|favou?rites?|recents?|camera(?: roll)?|screenshots?|downloads?|imports?|"
    r"selfies?|videos?|photos?|pictures?|instagram|whatsapp.*|telegram.*|wallpapers?|memes?|"
    r"screen recordings?|live photos?|bursts?|panoramas?|portraits?|\d{4}(?:[-./]\d{1,2})?)$",
    re.I,
)
MONTHS = "January February March April May June July August September October November December"


def words(name: str) -> list[str]:
    return fold_title(name).split()


def same_person(a: str, b: str) -> bool:
    """ "Lauren" is "Lauren Nicole Van Matre"; "Alex Van Matre" is "Alexander James Van
    Matre": the same first name (or one starting the other) and, when both have one, the same
    last name."""
    wa, wb = words(a), words(b)
    if not wa or not wb:
        return False
    if wa == wb:
        return True
    first = wa[0].startswith(wb[0]) or wb[0].startswith(wa[0])
    if len(wa) == 1 or len(wb) == 1:
        return first and min(len(wa[0]), len(wb[0])) >= 3
    return first and wa[-1] == wb[-1]


def listed(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def where(albums: list[str]) -> str:
    return f" ({', '.join(albums[:2])})" if albums else ""


def when(start: str | None, end: str | None) -> str:
    """ "from June 2024", or "from June to August 2024"."""

    def month(iso: str | None) -> tuple[str, str] | None:
        if not iso or len(iso) < 7 or not iso[:4].isdigit():
            return None
        m = int(iso[5:7]) if iso[5:7].isdigit() else 0
        return (MONTHS.split()[m - 1] if 1 <= m <= 12 else "", iso[:4])

    a, b = month(start), month(end)
    if a is None:
        return ""
    if b is None or b == a:
        return f" from {a[0]} {a[1]}".replace("  ", " ")
    if a[1] == b[1]:
        return f" from {a[0]} to {b[0]} {a[1]}"
    return f" from {a[0]} {a[1]} to {b[0]} {b[1]}"


class PhotosReader:
    def __init__(self, brain: Brain, directory: DirectoryReader):
        self.brain = brain
        self.directory = directory

    def state_of(self, owner: str) -> dict:
        raw = self.brain.db.meta(f"photos:{owner}")
        return json.loads(raw) if raw else {"state": "unknown"}

    def _note(self, owner: str, state: str, **extra) -> dict:
        out = {"state": state, "at": time.time()} | extra
        self.brain.db.set_meta(f"photos:{owner}", json.dumps(out))
        return out

    def owners(self) -> set[str]:
        return {r["owner"] for r in self.brain.db.rows("SELECT DISTINCT owner FROM entries")} - {
            SHARED
        }

    async def round(self, owners: set[str] | None = None, force: bool = False) -> dict:
        """Link people named in answers to their Immich face, then ask about a few new people
        and albums in each brain whose owner has Immich connected."""
        totals = {"asked": 0, "linked": 0, "brains": 0}
        for owner in sorted(owners if owners is not None else self.owners()):
            if not self.brain.settings(owner).get("ask_photos", True):
                continue
            try:
                totals["linked"] += await self.link_pending(owner)
                if force or self.due(owner):
                    totals["asked"] += await self.ask(owner)
                    totals["brains"] += 1
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                log.warning("Brain couldn't read Immich photos for %s: %s", owner, exc)
                self._note(owner, "error", error=str(exc)[:200])
        return totals

    def due(self, owner: str) -> bool:
        last = float(self.brain.db.meta(f"photos_at:{owner}") or 0)
        return time.time() - last >= SCAN_HOURS * 3600

    async def connected(self, owner: str) -> bool:
        try:
            status = await self.directory.call("GET", "/api/immich", owner)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (401, 403, 404):
                self._note(owner, "not_connected")
                return False
            raise
        if not (status or {}).get("connected"):
            self._note(owner, "not_connected", linked=bool((status or {}).get("linked")))
            return False
        return True

    def asked_before(self, owner: str, immich_id: str) -> bool:
        return bool(
            self.brain.db.one(
                "SELECT 1 FROM questions WHERE owner = ? AND subject LIKE ?",
                (owner, f'%"immich_id": "{immich_id}"%'),
            )
            or self.brain.db.one(
                "SELECT 1 FROM photo_people WHERE owner = ? AND immich_id = ?", (owner, immich_id)
            )
        )

    def open_photo_questions(self, owner: str) -> int:
        return len([
            q for q in self.brain.db.rows(
                "SELECT subject FROM questions WHERE owner = ? AND status = 'open'", (owner,)
            )
            if q["subject"] and '"check": "photo_' in q["subject"]
        ])  # fmt: skip

    def known_names(self, owner: str, contacts: list[dict]) -> tuple[list[str], set[str]]:
        """Names Brain or Directory already has for this person's people (theirs included),
        and the Immich people their contacts are already linked to."""
        names = [
            r["title"]
            for r in self.brain.db.rows(
                "SELECT title FROM entries WHERE owner = ? AND kind = 'person' "
                "AND status = 'active'",
                (owner,),
            )
        ]
        names += [r["name"] for r in self.brain.db.rows(
            "SELECT name FROM not_people WHERE owner = ?", (owner,)
        )]  # fmt: skip
        linked: set[str] = set()
        for c in contacts:
            if c.get("name"):
                names.append(c["name"])
            im = c.get("immich") or {}
            if im.get("type") == "person" and im.get("id"):
                linked.add(str(im["id"]))
        own = self.brain.self_name(owner)
        if own:
            names.append(own)
        return names, linked

    def is_known(self, owner: str, name: str, names: list[str]) -> bool:
        if self.brain.is_self_ref(name, owner):
            return True
        return any(same_person(name, n) for n in names)

    async def ask(self, owner: str) -> int:
        """Ask about a few people and albums in this person's photos Brain doesn't know."""
        self.brain.db.set_meta(f"photos_at:{owner}", str(time.time()))
        if not await self.connected(owner):
            return 0
        room = PER_ROUND - self.open_photo_questions(owner)
        if room <= 0:
            self._note(owner, "linked", asked=0)
            return 0
        found = await self.directory.call(
            "GET", "/api/immich/people", owner, params={"unnamed": "true", "limit": 500}
        )
        people = [p for p in found or [] if isinstance(p, dict) and p.get("id")]
        contacts = await self.directory.contacts(owner)
        names, linked = self.known_names(owner, contacts)
        named = [
            p for p in people
            if p.get("name") and str(p["id"]) not in linked
            and not self.is_known(owner, p["name"], names)
            and not self.asked_before(owner, str(p["id"]))
        ]  # fmt: skip
        faces = [
            p for p in people
            if not p.get("name") and str(p["id"]) not in linked
            and not self.asked_before(owner, str(p["id"]))
        ]  # fmt: skip
        picked = (named[: SUMMARIES // 2] + faces)[:SUMMARIES]
        if len(picked) < SUMMARIES:
            picked += [p for p in named[SUMMARIES // 2 :] if p not in picked][
                : SUMMARIES - len(picked)
            ]
        candidates: list[dict] = []
        for p in picked:
            try:
                s = await self.directory.call("GET", f"/api/immich/people/{p['id']}/summary", owner)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (400, 404, 409, 502):
                    continue
                raise
            photos = int((s or {}).get("photos") or 0)
            albums = [str(a.get("name")) for a in (s or {}).get("albums") or [] if a.get("name")]
            albums = [a for a in albums if not PLAIN_ALBUM.match(a.strip())]
            if p.get("name"):
                if photos < NAMED_PHOTOS:
                    continue
            elif photos < FACE_PHOTOS and len(albums) < FACE_ALBUMS:
                continue
            candidates.append({"person": p, "photos": photos, "albums": albums})
        candidates.sort(key=lambda c: -c["photos"])
        asked = 0
        for c in candidates:
            if asked >= room:
                break
            asked += self.ask_person(owner, c["person"], c["photos"], c["albums"]) is not None
        if asked < room:
            asked += await self.ask_album(owner)
        self._note(owner, "linked", asked=asked)
        return asked

    def ask_person(self, owner: str, p: dict, photos: int, albums: list[str]) -> dict | None:
        name = (p.get("name") or "").strip()
        shown_in = f"They're in {photos} of your photos{where(albums)}."
        if name:
            text = f"Who is {name}? {shown_in}"
            why = f"Immich knows {name}'s face, but Brain doesn't know who they are to you."
        else:
            text = f"Who's this? {shown_in}"
            why = "Immich found this face in many of your photos, but nobody has named it."
        subject = {
            "check": "photo_person" if name else "photo_face",
            "immich_id": str(p["id"]),
            "title": name,
            "kind": "person",
            "photos": photos,
            "albums": albums[:5],
        }
        source = SOURCE | ({"open": p["open_url"]} if p.get("open_url") else {})
        return self.brain.ask(
            text, "people", None, why, weight=self.weight(photos), owner=owner,
            subject=subject, source=source,
        )  # fmt: skip

    async def ask_album(self, owner: str) -> int:
        """One question about a big album Brain has nothing on: what was it?"""
        albums = await self.directory.call(
            "GET", "/api/immich/albums", owner, params={"limit": 200}
        )
        titles = {
            fold_title(r["title"])
            for r in self.brain.db.rows(
                "SELECT title FROM entries WHERE owner = ? AND status = 'active'", (owner,)
            )
        }
        fresh = [
            a for a in albums or []
            if isinstance(a, dict) and a.get("id") and a.get("name")
            and int(a.get("count") or 0) >= ALBUM_PHOTOS
            and not PLAIN_ALBUM.match(str(a["name"]).strip())
            and fold_title(a["name"]) not in titles
            and not self.asked_before(owner, str(a["id"]))
        ]  # fmt: skip
        fresh.sort(key=lambda a: (a.get("start_date") or "", int(a.get("count") or 0)),
                   reverse=True)  # fmt: skip
        for a in fresh[:1]:
            name = str(a["name"]).strip()
            count = int(a.get("count") or 0)
            subject = {
                "check": "photo_album",
                "immich_id": str(a["id"]),
                "title": name,
                "kind": "event",
                "link": "attends",
                "photos": count,
            }
            source = SOURCE | ({"open": a["open_url"]} if a.get("open_url") else {})
            why = f"An album of {count} photos{when(a.get('start_date'), a.get('end_date'))} " \
                  "in your Immich."  # fmt: skip
            q = self.brain.ask(
                f"What was “{name}”?", "photos", None, why, weight=self.weight(count) / 2,
                owner=owner, subject=subject, source=source,
            )  # fmt: skip
            return int(q is not None)
        return 0

    @staticmethod
    def weight(photos: int) -> float:
        return round(min(10.0, 1.0 + math.log10(max(1, photos))), 2)

    async def link_pending(self, owner: str) -> int:
        """People named in answers: once Directory has their contact, link it to their Immich
        face, so their photos show on the contact."""
        done = 0
        for row in self.brain.db.rows(
            "SELECT * FROM photo_people WHERE owner = ? AND linked = 0", (owner,)
        ):
            e = self.brain.db.entry(row["entry_id"])
            link = self.brain.db.one(
                "SELECT contact_id FROM contact_links WHERE entry_id = ?", (row["entry_id"],)
            )
            if e is None or e["status"] != "active":
                self._linked(row, 2)
                continue
            if link is None:
                if time.time() - row["at"] > LINK_DAYS * 86400:
                    self._linked(row, 2)
                continue
            try:
                c = await self.directory.contact(link["contact_id"], owner)
                if c is None or (c.get("immich") or {}).get("id"):
                    self._linked(row, 1 if c is not None else 2)
                    continue
                await self.directory.call(
                    "POST", f"/api/contacts/{link['contact_id']}/immich", owner,
                    json={"type": "person", "id": row["immich_id"]},
                )  # fmt: skip
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (400, 403, 404, 409):
                    self._linked(row, 2)
                    continue
                raise
            self._linked(row, 1)
            done += 1
        return done

    def _linked(self, row: dict, value: int) -> None:
        self.brain.db.run(
            "UPDATE photo_people SET linked = ? WHERE owner = ? AND immich_id = ?",
            (value, row["owner"], row["immich_id"]),
        )

    async def face(self, qid: str) -> str | None:
        """The face a photo question is about, as a data URL (read as the question's owner)."""
        q = self.brain.question(qid)
        subject = json.loads(q["subject"]) if q.get("subject") else {}
        if subject.get("check") not in ("photo_person", "photo_face"):
            raise BrainError("This question has no face.", 404)
        owner = q["owner"]
        resp = await self.directory.http().get(
            f"{self.directory.url}/api/immich/people/{subject['immich_id']}/face",
            headers=self.directory.headers(owner if owner != OWNER else None), timeout=20,
        )  # fmt: skip
        media = resp.headers.get("content-type", "").split(";")[0].strip()
        if resp.status_code != 200 or not media.startswith("image/"):
            return None
        if len(resp.content) > MAX_FACE:
            return None
        return f"data:{media};base64," + base64.b64encode(resp.content).decode()
