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

Brain and Directory stay in step both ways, all in ``DirectoryReader.sync`` (AMY-233):
merging two people merges their contacts (Directory's own merge, undone with the merge here);
relationships between people (sister, partner, works with, manages) become relationships
between their contacts and the other way round, and removing one on either side removes the
other; renaming a person renames the contact Brain links them to and the other way round; a
merge done in Directory merges the two people here. Only relationships of the owner's own
brain are kept in step: shared knowledge belongs to no one's address book.

Brain reads with Directory's key and ``X-Amy-As: <owner>``, so each brain only sees and changes
its owner's contacts and what's public. Without Directory nothing here runs.
"""

import base64
import json
import logging
import re
from contextlib import contextmanager

import httpx
from amy_common.identity import Actor, current, use

from app.brain import OWNER, SHARED, Brain, BrainError, as_amy
from app.db import now

log = logging.getLogger(__name__)

AS = "X-Amy-As"
MAX_FACE = 300_000
KEPT_IN_STEP = {"tasks"}
FROM_THE_PERSON = {"", "ai-platform", "brain"}
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE = re.compile(r"(?<![\w-])\+?\d[\d ().-]{6,}\d(?![\w-])")
BIRTHDAY = re.compile(
    r"\b(?:birthday|born|date of birth|dob)\b[^0-9\n]{0,20}((?:\d{4}-)?\d{2}-\d{2})\b", re.I
)
TO_DIRECTORY = (
    (("grand", "cousin", "aunt", "uncle", "niece", "nephew", "in_law"), "family", False),
    (("sibling", "sister", "brother"), "sibling", False),
    (("child_of", "son_of", "daughter_of"), "parent", True),
    (("parent", "mother", "father"), "parent", False),
    (("married", "partner", "spouse", "wife", "husband", "girlfriend", "boyfriend"), "partner",
     False),
    (("family",), "family", False),
    (("friend",), "friend", False),
    (("reports_to",), "manages", True),
    (("manages", "boss"), "manages", False),
    (("works_with", "colleague", "coworker", "co_worker", "teammate"), "works_with", False),
    (("assistant",), "assistant", False),
    (("client",), "client", False),
    (("introduced",), "introduced", False),
)  # fmt: skip
FROM_DIRECTORY = {
    "sibling": "sibling_of",
    "parent": "parent_of",
    "partner": "partner_of",
    "family": "family_of",
    "friend": "friend_of",
    "manages": "manages",
    "works_with": "works_with",
    "assistant": "assistant_to",
    "client": "client_of",
    "introduced": "introduced",
}
SYMMETRIC = {"works_with", "partner", "sibling", "family", "friend"}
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


def to_directory(link_type: str) -> tuple[str, bool] | None:
    """The Directory relationship for a Brain link type between two people, and whether it
    runs the other way (Brain's "child of" is Directory's "parent" from the other end)."""
    t = (link_type or "").lower()
    for names, kind, flip in TO_DIRECTORY:
        if any(n in t for n in names):
            return kind, flip
    return None


def pair(a: str, b: str, kind: str) -> tuple:
    """A relationship's identity: either way round for ones that go both ways."""
    return (*sorted((a, b)), kind) if kind in SYMMETRIC else (a, b, kind)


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
        self.reshaped: set[str] = set()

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

    async def picture(
        self, contact_id: str, owner: str, small: bool = False
    ) -> tuple[bytes, str] | None:
        """The contact's picture and its type: Directory answers from their photo or the Immich
        face they're linked to, so Brain never holds an Immich key (AMY-225). ``small`` asks
        for the square thumbnail lists use (Directory 0.8+), else the full picture."""
        paths = ["/face/small", "/face"] if small else ["/face"]
        for tail in paths:
            resp = await self.http().get(
                f"{self.url}/api/contacts/{contact_id}{tail}", headers=self.headers(owner),
                timeout=20,
            )  # fmt: skip
            media = resp.headers.get("content-type", "").split(";")[0].strip()
            if resp.status_code == 200 and media.startswith("image/"):
                return (resp.content, media) if len(resp.content) <= MAX_FACE else None
            if resp.status_code != 404:
                return None
        return None

    async def face(self, contact_id: str, owner: str) -> str | None:
        """The contact's picture as a data URL, or None."""
        got = await self.picture(contact_id, owner)
        if got is None:
            return None
        return f"data:{got[1]};base64," + base64.b64encode(got[0]).decode()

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
        """Whether Brain should add this person to the owner's contacts on its own: only
        people known to be real (AMY-253) that the person told Brain about, or that Brain read
        about and the person then said are real. People an app keeps in step (Tasks, a
        calendar) stay in that app."""
        if e["owner"] == SHARED or e.get("self_of") or e["status"] != "active":
            return False
        if not e.get("human") or (e.get("source_app") or "") in KEPT_IN_STEP:
            return False
        if (e.get("source_app") or "") not in FROM_THE_PERSON and not self.brain.db.one(
            "SELECT 1 FROM entry_sources WHERE entry_id = ?", (e["id"],)
        ):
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

    async def outbox(self) -> int:
        """What Brain asked Directory to do and Directory hasn't yet: remove a contact Brain
        added, merge two contacts, undo a merge. Kept until Directory answers. Owners whose
        contacts Directory merged or unmerged are noted in ``self.reshaped``: Directory's undo
        puts back its contacts as they were, which can drop relationships made since."""
        done = 0
        self.reshaped = set()
        for t in self.brain.db.rows(
            "SELECT * FROM directory_todo WHERE COALESCE(status, 'pending') = 'pending' ORDER BY at"
        ):
            payload = json.loads(t["payload"] or "{}")
            try:
                if t["action"] == "delete":
                    if payload.get("not_person"):
                        resp = await self.http().delete(
                            f"{self.url}/api/contacts/{t['contact_id']}",
                            params={"not_person": "true"}, headers=self.headers(t["owner"]),
                            timeout=20,
                        )  # fmt: skip
                        resp.raise_for_status()
                        self.brain.db.run(
                            "UPDATE directory_todo SET status = 'done', result = ? WHERE id = ?",
                            (resp.headers.get("x-activity-id"), t["id"]),
                        )
                        done += 1
                        continue
                    await self.call("DELETE", f"/api/contacts/{t['contact_id']}", t["owner"])
                elif t["action"] == "merge":
                    merged = await self.call(
                        "POST", "/api/duplicates/merge", t["owner"],
                        json={"merge": t["contact_id"], "into": payload["into"]},
                    )  # fmt: skip
                    self.brain.db.run(
                        "UPDATE directory_todo SET status = 'done', result = ? WHERE id = ?",
                        ((merged or {}).get("activity_id"), t["id"]),
                    )
                    self.reshaped.add(t["owner"])
                    done += 1
                    continue
                elif t["action"] == "undo":
                    self.reshaped.add(t["owner"])
                    await self.call("POST", f"/api/activity/{payload['activity']}/undo", t["owner"])
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code >= 500:
                    continue
                if t["action"] == "merge":
                    log.warning("Directory wouldn't merge contacts: %s", exc.response.text[:200])
                    self.brain.db.run(
                        "UPDATE directory_todo SET status = 'failed', result = ? WHERE id = ?",
                        (exc.response.text[:200], t["id"]),
                    )
                    continue
            except (httpx.HTTPError, ValueError, KeyError):
                continue
            self.brain.db.run("DELETE FROM directory_todo WHERE id = ?", (t["id"],))
            done += 1
        return done

    async def followed(self, link: dict, owner: str) -> dict | None:
        """The contact an entry was linked to, or the one Directory merged it into."""
        try:
            return await self.contact(link["contact_id"], owner)
        except (httpx.HTTPError, ValueError):
            return None

    async def sync(self, owners: set[str] | None = None) -> dict:
        """Keep every brain's people and Directory in step: link each person entry to its
        contact, move contact details to Directory, carry renames and merges both ways, and
        keep relationships between people the same on both sides."""
        totals = {"linked": 0, "unlinked": 0, "moved": 0, "added": 0, "brains": 0,
                  "renamed": 0, "merged": 0, "related": 0, "unrelated": 0}  # fmt: skip
        totals["removed"] = await self.outbox()
        totals["people_again"] = await self.undone_there()
        self.brain.db.run(
            "DELETE FROM contact_links WHERE entry_id IN (SELECT id FROM entries "
            "WHERE kind != 'person' OR status != 'active')"
        )
        rows = self.brain.db.rows(
            "SELECT * FROM entries WHERE kind = 'person' AND status = 'active'"
        )
        by_owner: dict[str, list[dict]] = {}
        for r in rows:
            if owners is None or r["owner"] in owners:
                by_owner.setdefault(r["owner"], []).append(r)
        for owner in owners or ():
            by_owner.setdefault(owner, [])
        for owner, entries in by_owner.items():
            try:
                contacts = await self.contacts(owner)
            except (httpx.HTTPError, ValueError) as exc:
                log.warning("Brain couldn't read Directory for %s: %s", owner, exc)
                continue
            totals["brains"] += 1
            by_id = {c["id"]: c for c in contacts}
            self_user = (self.brain.owner_name() if owner == OWNER else owner) or None
            for e in entries:
                if self.brain.db.entry(e["id"]) is None:
                    continue
                await self.one_person(owner, e, contacts, by_id, self_user, totals)
            if owner != SHARED:
                try:
                    await self.relations(owner, by_id, totals)
                except (httpx.HTTPError, ValueError) as exc:
                    log.warning("Brain couldn't keep relationships in step: %s", exc)
        return totals

    async def one_person(
        self,
        owner: str,
        e: dict,
        contacts: list[dict],
        by_id: dict,
        self_user: str | None,
        totals: dict,
    ) -> None:
        link = self.brain.db.one("SELECT * FROM contact_links WHERE entry_id = ?", (e["id"],))
        c = by_id.get(link["contact_id"]) if link else None
        if link and c is None:
            c = await self.followed(link, owner)
            if c is not None:
                by_id[c["id"]] = c
            if c is not None and c.get("merged_from"):
                if self.merged_there(owner, e, c):
                    totals["merged"] += 1
                    return
        if c is None:
            c = self.match(e, contacts, self_user)
        if owner != SHARED and e.get("source_app") not in KEPT_IN_STEP:
            moved, c = await self.move(owner, e, c)
            totals["moved"] += moved
        if c is None and self.was_linked(e):
            if link and await self.removed_as_not_person(owner, e, link):
                return
            self.brain.not_a_contact(e["id"], e["owner"])
        elif c is None and self.wanted(e):
            c = await self.add(owner, e)
            totals["added"] += c is not None
            if c is not None:
                by_id[c["id"]] = c
            return
        if c is not None and link and owner != SHARED:
            renamed, c, e = await self.rename(owner, e, c, link)
            totals["renamed"] += renamed
        totals["linked" if c else "unlinked"] += self.set_link(e, c)

    async def removed_as_not_person(self, owner: str, e: dict, link: dict) -> bool:
        """The contact was deleted in Directory as "not a person": Brain keeps what it knows
        as a thing, not a person (AMY-253). Undoing either side undoes both."""
        try:
            found = await self.call(
                "GET", "/api/contacts/removed", owner, params={"ids": link["contact_id"]}
            )
        except (httpx.HTTPError, ValueError):
            return False
        why = ((found or {}).get("removed") or {}).get(link["contact_id"])
        if not why or not why.get("not_person") or e.get("self_of"):
            return False
        with acting_for(owner), as_amy():
            self.brain.not_a_person(e["id"], "thing", from_directory=why.get("activity_id"))
        return True

    async def undone_there(self) -> int:
        """A "not a person" removal Directory undid: the contact is back, so the person is a
        person again here too."""
        back = 0
        for a in self.brain.db.rows(
            "SELECT * FROM activity WHERE action = 'not_person' AND undone = 0 AND at > ?",
            (now() - 90 * 86400,),
        ):
            before = json.loads(a["before"] or "{}")
            link = before.get("link") or {}
            if not before.get("from_directory") or not link.get("contact_id"):
                continue
            c = await self.contact(link["contact_id"], a["owner"])
            if c is None:
                continue
            with acting_for(a["owner"]):
                before["from_directory"] = None
                self.brain.db.update("activity", a["id"], {"before": json.dumps(before)})
                self.brain.undo(a["id"])
            back += 1
        return back

    def merged_there(self, owner: str, e: dict, c: dict) -> bool:
        """Directory merged this person's contact into another person's: they're one person,
        so merge the two entries here too (undoable from Activity)."""
        other = self.brain.db.one(
            "SELECT l.entry_id FROM contact_links l JOIN entries x ON x.id = l.entry_id "
            "WHERE l.contact_id = ? AND l.owner = ? AND l.entry_id != ? AND x.kind = 'person' "
            "AND x.status = 'active'",
            (c["id"], owner, e["id"]),
        )
        self.set_link(e, c)
        if other is None or e.get("self_of"):
            return False
        with acting_for(owner), as_amy():
            self.brain.merge(e["id"], other["entry_id"])
        return True

    async def rename(self, owner: str, e: dict, c: dict, link: dict) -> tuple[int, dict, dict]:
        """A rename on one side, carried to the other: the person renamed in Brain renames
        their own contact, and a contact renamed in Directory renames the person here."""
        title, name = link.get("title"), link.get("name")
        if not title or e.get("self_of") or e.get("source_app") in KEPT_IN_STEP:
            return 0, c, e
        brain_side = e["title"] != title and c["name"] == name
        directory_side = c["name"] != name and e["title"] == title
        if brain_side and c.get("mine") and not c.get("member"):
            try:
                c = await self.call(
                    "PATCH", f"/api/contacts/{c['id']}", owner, json={"name": e["title"]}
                )
            except (httpx.HTTPError, ValueError) as exc:
                log.warning("Brain couldn't rename %s in Directory: %s", name, exc)
                return 0, c, e
            return 1, c, e
        if directory_side and fold(c["name"]) != fold(e["title"]):
            with acting_for(owner), as_amy():
                self.brain.update(e["id"], {"title": c["name"]}, adopt=False)
            return 1, c, self.brain.db.entry(e["id"])
        return 0, c, e

    async def relations(self, owner: str, by_id: dict, totals: dict) -> None:
        """Relationships between people the same in Brain and in Directory. Each pair Brain
        kept in step is remembered, so a relationship removed on one side is removed on the
        other; one made in Directory is learned here; Directory's own other ones are left."""
        try:
            there = {r["id"]: r for r in await self.call("GET", "/api/relations", owner)}
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return
            raise
        linked = {
            r["entry_id"]: r["contact_id"]
            for r in self.brain.db.rows("SELECT * FROM contact_links WHERE owner = ?", (owner,))
        }
        people = {
            cid: eid
            for eid, cid in linked.items()
            if (x := self.brain.db.entry(eid)) and x["kind"] == "person"
        }

        def mine(cid: str) -> bool:
            return bool(by_id.get(cid, {}).get("mine"))

        want: dict[str, tuple] = {}
        for lk in self.brain.db.rows(
            "SELECT * FROM links WHERE owner = ? AND status = 'active'", (owner,)
        ):
            m = to_directory(lk["type"])
            a, b = linked.get(lk["from_id"]), linked.get(lk["to_id"])
            if m is None or not a or not b or a == b:
                continue
            kind, flip = m
            if flip:
                a, b = b, a
            if not mine(a):
                if kind in SYMMETRIC and mine(b):
                    a, b = b, a
                else:
                    continue
            want[lk["id"]] = (a, b, kind)
        kept = self.brain.db.rows("SELECT * FROM contact_relations WHERE owner = ?", (owner,))
        settled: set[str] = set()
        for m in kept:
            rel = there.get(m["relation_id"])
            in_brain = self.brain.db.link(m["link_id"]) is not None
            drop = True
            if rel is None and in_brain and m["link_id"] in want:
                ends = m["from_contact"] in by_id and m["to_contact"] in by_id
                if ends and owner not in self.reshaped and self.forget_link(owner, m["link_id"]):
                    want.pop(m["link_id"])
                    totals["unrelated"] += 1
            elif rel is not None:
                same = m["link_id"] in want and pair(rel["from_id"], rel["to_id"], rel["type"]) == (
                    pair(*want[m["link_id"]])
                )
                if same:
                    drop = False
                    settled.add(m["link_id"])
                    there.pop(rel["id"])
                    self.brain.db.run(
                        "UPDATE contact_relations SET from_contact = ?, to_contact = ? "
                        "WHERE link_id = ?",
                        (rel["from_id"], rel["to_id"], m["link_id"]),
                    )
                else:
                    await self.ask_directory("DELETE", f"/api/relations/{rel['id']}", owner)
                    there.pop(rel["id"])
                    totals["unrelated"] += 1
            if drop:
                self.brain.db.run(
                    "DELETE FROM contact_relations WHERE link_id = ?", (m["link_id"],)
                )
        for link_id, (a, b, kind) in want.items():
            if link_id in settled:
                continue
            found = next(
                (r for r in there.values() if pair(r["from_id"], r["to_id"], r["type"]) ==
                 pair(a, b, kind)),
                None,
            )  # fmt: skip
            if found is not None:
                rel_id = there.pop(found["id"])["id"]
            else:
                made = await self.ask_directory(
                    "POST", "/api/relations", owner, json={"from_id": a, "to_id": b, "type": kind}
                )
                if made is None:
                    continue
                rel_id = made["relation_id"]
                totals["related"] += 1
            self.remember(owner, link_id, rel_id, a, b, kind)
        for rel in there.values():
            await self.learn_relation(owner, rel, people, totals)

    async def ask_directory(self, method: str, path: str, owner: str, **kw) -> dict | None:
        """One change in Directory; one it refuses (gone, not the owner's) is skipped, not fatal."""
        try:
            return await self.call(method, path, owner, **kw) or {}
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code >= 500:
                raise
            log.warning("Directory refused %s %s: %s", method, path, exc.response.text[:200])
            return None

    def forget_link(self, owner: str, link_id: str) -> bool:
        """Removed in Directory, so removed here too (undoable from Activity)."""
        try:
            with acting_for(owner):
                self.brain.unlink(link_id)
        except BrainError as exc:
            log.warning("Brain couldn't remove a relationship Directory removed: %s", exc)
            return False
        return True

    async def learn_relation(self, owner: str, rel: dict, people: dict, totals: dict) -> None:
        """A relationship made in Directory between two people this brain knows: learn it."""
        a, b = people.get(rel["from_id"]), people.get(rel["to_id"])
        kind = FROM_DIRECTORY.get(rel["type"])
        if (
            not a
            or not b
            or not kind
            or self.brain.db.one(
                "SELECT 1 FROM contact_relations WHERE relation_id = ?", (rel["id"],)
            )
        ):
            return
        same = None
        for lk in self.brain.db.rows(
            "SELECT * FROM links WHERE owner = ? AND ((from_id = ? AND to_id = ?) OR "
            "(from_id = ? AND to_id = ?))",
            (owner, a, b, b, a),
        ):
            m = to_directory(lk["type"])
            if m and m[0] == rel["type"]:
                same = lk
                break
        if same is None:
            try:
                with acting_for(owner):
                    same = self.brain.link(a, b, kind)
            except BrainError as exc:
                log.warning("Brain couldn't learn a relationship from Directory: %s", exc)
                return
            totals["related"] += 1
        self.remember(owner, same["id"], rel["id"], rel["from_id"], rel["to_id"], rel["type"])

    def remember(self, owner: str, link_id: str, rel_id: str, a: str, b: str, kind: str) -> None:
        self.brain.db.run(
            "INSERT OR REPLACE INTO contact_relations (link_id, owner, relation_id, from_contact, "
            "to_contact, type) VALUES (?, ?, ?, ?, ?, ?)",
            (link_id, owner, rel_id, a, b, kind),
        )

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
        """Remember which contact a person is, with both names as they are now (so the next
        sync can tell which side renamed them)."""
        have = self.brain.db.one("SELECT * FROM contact_links WHERE entry_id = ?", (e["id"],))
        if c is None:
            if have:
                self.brain.db.run("DELETE FROM contact_links WHERE entry_id = ?", (e["id"],))
                return 1
            return 0
        if (
            have
            and have["contact_id"] == c["id"]
            and have["name"] == c["name"]
            and have["title"] == e["title"]
        ):
            return 0
        self.brain.db.run(
            "INSERT INTO contact_links (entry_id, owner, contact_id, name, member, linked_at, "
            "title) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(entry_id) DO UPDATE SET "
            "contact_id = excluded.contact_id, name = excluded.name, member = excluded.member, "
            "linked_at = excluded.linked_at, title = excluded.title",
            (e["id"], e["owner"], c["id"], c["name"], c.get("member"), now(), e["title"]),
        )
        return 0 if have else 1
