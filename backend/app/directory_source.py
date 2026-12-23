"""Brain and Directory (AMY-195): Directory keeps contact details, Brain keeps knowledge.

Each person entry is linked to the matching contact (same name, or an email the entry mentions)
among the brain owner's own contacts and the public Directory; a brain's You entry links to its
owner's own card. The entry then shows the contact's details, read from Directory when someone
opens it, instead of keeping them.

Emails, phone numbers and birthdays written into a person entry by hand, by Amy or from a chat
move to Directory: they're added to the linked contact (or to a new private contact in the
owner's address book when there's none) and taken out of the entry. Entries an app keeps in
step (Tasks) are left alone, and so is shared knowledge, which belongs to no one's address book.

People a person tells Brain about themselves (added by hand, an answered question, a talk with
Amy, or a chat) are added to their contacts in Directory when Directory has no one by that name
(AMY-206): saying "Lauren is my sister" puts Lauren in Directory. People Brain only read about
in a document aren't added (they're often characters or public figures), unless the person asks
from the entry. Undo takes the contact out again, and "Not a contact" stops it for good.

Brain reads with Directory's key and ``X-Amy-As: <owner>``, so each brain only sees and changes
its owner's contacts and what's public. Without Directory nothing here runs.
"""

import logging
import re
from contextlib import contextmanager

import httpx
from amy_common.identity import Actor, current, use

from app.brain import OWNER, SHARED, Brain, as_amy
from app.db import now

log = logging.getLogger(__name__)

AS = "X-Amy-As"
KEPT_IN_STEP = {"tasks"}
FROM_THE_PERSON = {"", "ai-platform", "brain"}
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE = re.compile(r"(?<![\w-])\+?\d[\d ().-]{6,}\d(?![\w-])")
BIRTHDAY = re.compile(
    r"\b(?:birthday|born|date of birth|dob)\b[^0-9\n]{0,20}((?:\d{4}-)?\d{2}-\d{2})\b", re.I
)
LABELLED = re.compile(
    r"^\s*[-*]?\s*(?:e-?mail|phone|mobile|cell|tel|birthday|born)\s*[:=-]?\s*$", re.I
)


def fold(text: str) -> str:
    return " ".join((text or "").casefold().split())


def found_details(text: str) -> list[dict]:
    """Contact details written in an entry's text, as Directory fields."""
    out: list[dict] = []
    for m in EMAIL.finditer(text or ""):
        out.append({"kind": "email", "value": m.group(0), "label": ""})
    for m in BIRTHDAY.finditer(text or ""):
        out.append({"kind": "birthday", "value": m.group(1), "label": ""})
    rest = BIRTHDAY.sub(" ", EMAIL.sub(" ", text or ""))
    for m in PHONE.finditer(rest):
        if sum(c.isdigit() for c in m.group(0)) >= 7 and not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}", m.group(0)
        ):
            out.append({"kind": "phone", "value": m.group(0).strip(), "label": ""})
    return out


def without_details(text: str, fields: list[dict]) -> str:
    """The entry's text with those details taken out, and lines left empty dropped."""
    lines = []
    for line in (text or "").splitlines():
        cut = line
        for f in fields:
            cut = BIRTHDAY.sub("", cut) if f["kind"] == "birthday" else cut.replace(f["value"], "")
        if cut != line:
            cut = re.sub(r"\(\s*\)|\[\s*\]", "", cut).strip(" ,;:-–")
            if not cut or LABELLED.match(cut):
                continue
        lines.append(cut)
    return "\n".join(lines).strip()


@contextmanager
def acting_for(owner: str):
    """Change a brain as its owner would (the service is the install's owner)."""
    before = current()
    if owner not in (OWNER, SHARED):
        use(Actor(owner, "member"))
    try:
        yield
    finally:
        use(before)


class DirectoryReader:
    def __init__(self, brain: Brain, url: str, key: str, http):
        self.brain = brain
        self.url = url.rstrip("/")
        self.key = key
        self.http = http

    def username_of(self, owner: str) -> str | None:
        """The Directory username a brain belongs to (None for the install's owner's key)."""
        if owner == OWNER:
            return None
        return owner

    def headers(self, owner: str | None) -> dict:
        h = {"Authorization": f"Bearer {self.key}"}
        if owner and owner not in (OWNER, SHARED):
            h[AS] = owner
        return h

    async def call(self, method: str, path: str, owner: str | None, **kw):
        resp = await self.http().request(
            method, f"{self.url}{path}", headers=self.headers(owner), timeout=20, **kw
        )
        resp.raise_for_status()
        return None if resp.status_code == 204 else resp.json()

    async def contacts(self, owner: str) -> list[dict]:
        if owner == SHARED:
            return await self.call("GET", "/api/directory", None)
        return await self.call("GET", "/api/contacts", owner, params={"where": "all"})

    async def contact(self, contact_id: str, owner: str) -> dict | None:
        """One contact as the brain's owner sees it (public details only for shared ones)."""
        path = f"/api/directory/{contact_id}" if owner == SHARED else f"/api/contacts/{contact_id}"
        try:
            return await self.call("GET", path, None if owner == SHARED else owner)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (403, 404):
                return None
            raise

    def match(self, entry: dict, contacts: list[dict], self_user: str | None) -> dict | None:
        if entry.get("self_of"):
            mine = [
                c
                for c in contacts
                if c.get("member") and self_user and c["member"] == self_user.lower()
            ]
            return mine[0] if mine else None
        mails = {fold(m) for m in EMAIL.findall(entry.get("details") or "")}
        title = fold(entry["title"])
        best = None
        for c in contacts:
            if self_user and c.get("member") == self_user.lower():
                continue
            values = {fold(f["value"]) for f in c.get("fields") or [] if f["kind"] == "email"}
            if mails & values:
                return c
            if fold(c["name"]) == title and (
                best is None or (c.get("mine") and not best.get("mine"))
            ):
                best = c
        return best

    def wanted(self, e: dict) -> bool:
        """Whether Brain should add this person to the owner's contacts on its own."""
        if e["owner"] == SHARED or e.get("self_of") or e["status"] != "active":
            return False
        if (e.get("source_app") or "") not in FROM_THE_PERSON:
            return False
        return not self.brain.db.one("SELECT 1 FROM no_contact WHERE entry_id = ?", (e["id"],))

    def was_linked(self, e: dict) -> bool:
        """Linked before but no longer found: the contact was deleted in Directory, so Brain
        doesn't add them back."""
        return bool(self.brain.db.one("SELECT 1 FROM contact_links WHERE entry_id = ?", (e["id"],)))

    async def add(self, owner: str, e: dict) -> dict | None:
        """Add a person entry to its owner's contacts, and say so in Activity (with Undo)."""
        try:
            c = await self.call(
                "POST", "/api/contacts", owner, json={"name": e["title"], "tags": ["Brain"]}
            )
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("Brain couldn't add %s to Directory: %s", e["title"], exc)
            return None
        self.set_link(e, c)
        self.brain.log(
            e["owner"],
            "contact_added",
            "entry",
            e["id"],
            f"Added {e['title']} to your contacts in Directory",
            after={"contact_id": c["id"], "owner": e["owner"]},
        )
        return c

    async def add_one(self, entry_id: str) -> dict:
        """Someone asked from the entry: link the matching contact, or add one."""
        e = self.brain.db.entry(entry_id)
        if e is None or e["kind"] != "person":
            raise ValueError("Only people go in Directory.")
        contacts = await self.contacts(e["owner"])
        self_user = (self.brain.owner_name() if e["owner"] == OWNER else e["owner"]) or None
        c = self.match(e, contacts, self_user)
        if c is not None:
            self.set_link(e, c)
            return c
        c = await self.add(e["owner"], e)
        if c is None:
            raise httpx.HTTPError("Directory didn't take the new contact.")
        return c

    async def tidy(self) -> int:
        """Contacts Brain added and the person undid: remove them from Directory now."""
        done = 0
        for t in self.brain.db.rows("SELECT * FROM directory_todo"):
            try:
                await self.call("DELETE", f"/api/contacts/{t['contact_id']}", t["owner"])
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in (403, 404):
                    continue
            except (httpx.HTTPError, ValueError):
                continue
            self.brain.db.run("DELETE FROM directory_todo WHERE id = ?", (t["id"],))
            done += 1
        return done

    async def sync(self, owners: set[str] | None = None) -> dict:
        """Link every person entry to its contact and move contact details to Directory."""
        totals = {"linked": 0, "unlinked": 0, "moved": 0, "added": 0, "brains": 0}
        totals["removed"] = await self.tidy()
        rows = self.brain.db.rows(
            "SELECT * FROM entries WHERE kind = 'person' AND status = 'active'"
        )
        by_owner: dict[str, list[dict]] = {}
        for r in rows:
            if owners is None or r["owner"] in owners:
                by_owner.setdefault(r["owner"], []).append(r)
        for owner, entries in by_owner.items():
            try:
                contacts = await self.contacts(owner)
            except (httpx.HTTPError, ValueError) as exc:
                log.warning("Brain couldn't read Directory for %s: %s", owner, exc)
                continue
            totals["brains"] += 1
            self_user = (self.brain.owner_name() if owner == OWNER else owner) or None
            for e in entries:
                c = self.match(e, contacts, self_user)
                if owner != SHARED and e.get("source_app") not in KEPT_IN_STEP:
                    moved, c = await self.move(owner, e, c)
                    totals["moved"] += moved
                if c is None and self.was_linked(e):
                    self.brain.not_a_contact(e["id"], e["owner"])
                elif c is None and self.wanted(e):
                    c = await self.add(owner, e)
                    totals["added"] += c is not None
                    continue
                totals["linked" if c else "unlinked"] += self.set_link(e, c)
        return totals

    async def move(self, owner: str, e: dict, c: dict | None) -> tuple[int, dict | None]:
        """Put the contact details an entry's text has into Directory and out of the entry."""
        fields = found_details(e.get("details") or "")
        if not fields:
            return 0, c
        try:
            if c is not None and c.get("mine") and not c.get("member"):
                c = await self.call(
                    "POST", f"/api/contacts/{c['id']}/fields", owner, json={"fields": fields}
                )
            elif c is None:
                c = await self.call(
                    "POST", "/api/contacts", owner, json={"name": e["title"], "fields": fields}
                )
            elif not c.get("mine"):
                have = {fold(f["value"]) for f in c.get("fields") or []}
                fields = [f for f in fields if fold(f["value"]) not in have]
                if fields and (owner == SHARED or not c.get("member")):
                    return 0, c
                if fields:
                    own = await self.call(
                        "POST", "/api/contacts", owner, json={"name": c["name"], "fields": fields}
                    )
                    c = await self.call(
                        "POST", f"/api/contacts/{own['id']}/link", owner,
                        json={"username": c["member"]},
                    )  # fmt: skip
                fields = found_details(e.get("details") or "")
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("Brain couldn't save %s's details to Directory: %s", e["title"], exc)
            return 0, c
        with acting_for(owner), as_amy():
            self.brain.update(
                e["id"], {"details": without_details(e["details"], fields)}, adopt=False
            )
        return len(fields), c

    def set_link(self, e: dict, c: dict | None) -> int:
        have = self.brain.db.one("SELECT * FROM contact_links WHERE entry_id = ?", (e["id"],))
        if c is None:
            if have:
                self.brain.db.run("DELETE FROM contact_links WHERE entry_id = ?", (e["id"],))
                return 1
            return 0
        if have and have["contact_id"] == c["id"] and have["name"] == c["name"]:
            return 0
        self.brain.db.run(
            "INSERT INTO contact_links (entry_id, owner, contact_id, name, member, linked_at) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(entry_id) DO UPDATE SET "
            "contact_id = excluded.contact_id, name = excluded.name, member = excluded.member, "
            "linked_at = excluded.linked_at",
            (e["id"], e["owner"], c["id"], c["name"], c.get("member"), now()),
        )
        return 0 if have else 1
