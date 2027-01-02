"""What Amy knows, and who may see it (AMY-124).

- Each person has their own brain. The install's owner is stored as ``@owner`` (so their brain
  survives before and after accounts); everyone else by account name.
- Shared knowledge has owner ''. Admins add and edit it.
- Everything starts **private**. Private personal entries: only their owner (and Amy working
  for them). Private shared knowledge: Amy uses it when answering, but people can't browse it,
  except admins. **Public** entries can be seen by everyone signed in.
- Proposed entries (Ask before adding is on) are only shown to their owner until accepted.
- Every change is in the activity list, and can be undone.
- Files feed entries through ``entry_sources``: read again, a file replaces its own part; gone,
  its entries are flagged (AMY-149).
"""

import json
import re
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar

from amy_common.identity import Actor, current

from app import asking, people
from app.db import Database, new_id, now

OWNER = "@owner"
SHARED = ""
KINDS = (
    "person",
    "project",
    "organization",
    "place",
    "event",
    "fact",
    "preference",
    "decision",
    "howto",
    "topic",
    "thing",
    "character",
    "bot",
)
VISIBILITY = ("private", "public")
SENSITIVE = re.compile(
    r"(api[_ -]?key|password|passwd|secret|token|private key|ssh-|BEGIN [A-Z ]*PRIVATE|"
    r"\b(?:\d[ -]*?){13,19}\b|\bhf_[A-Za-z0-9]{10,}|\bsk-[A-Za-z0-9]{10,}|\bghp_[A-Za-z0-9]{10,})",
    re.I,
)
DEFAULTS = {"auto_analyze": True, "ask_first": False, "map_layout": "grouped", "ask_photos": True}
MAP_LAYOUTS = ("grouped", "clustered", "everything")
PEOPLE_LINKS = (
    "sibling_of",
    "parent_of",
    "partner_of",
    "family_of",
    "friend_of",
    "works_with",
    "manages",
)
SELF_WORDS = {"me", "you", "user", "the user", "myself", "i", "the person", "person", "owner"}
ABOUT_YOU = ("fact", "preference")
ABOUT_CHAT = re.compile(
    r"\b(assistants?|chatbot|the ai|amy (said|says|explained|suggested|recommended|noted|compared)|"
    r"i (explained|suggested|recommended|said|noted|told|compared)|"
    r"user (asked|questioned|wondered|inquired)|(to|in|into) (your |the |their )?memory)\b",
    re.I,
)
KIND_TAG = re.compile(r"\s*\((" + "|".join(KINDS) + r")\)\s*:?\s*", re.I)
RELATIVES = (
    "sister|brother|mother|mom|father|dad|wife|husband|partner|son|daughter|cousin|aunt|uncle|"
    "grandmother|grandfather|grandma|grandpa|niece|nephew|friend|boss|manager"
)
FAMILY = re.compile(r"\b(?i:(" + RELATIVES + r"))(?:\s+(?i:named|called))?\s+([A-Z][a-z]+)")
PETS = re.compile(
    r"\b(?i:(cat|dog|pet|kitten|puppy|bird|rabbit|horse|hamster|parrot|turtle|snake))(?i:s)?\b"
    r"[^.;]*?\b(?i:named|called)\s+([^.;]+)"
)
NAME = re.compile(r"\b[A-Z][a-z]+\b")
OLD_GAP = re.compile(r"^Tell me about ([A-Z][\w'-]*), your (\w+)\?$")
NOT_NAMES = {"The", "And", "Or", "But", "With", "Who", "Both"}
WORD = re.compile(r"[a-z0-9]+")
QUESTION_STOP = set(
    "what who whom whose when where which why how does did do is are was were the and for with "
    "your you their them this that about have has from into any some".split()
)


def fold_title(text) -> str:
    return " ".join(str(text or "").casefold().split())


def words(text: str) -> set[str]:
    return {w for w in WORD.findall((text or "").lower()) if len(w) > 2} - QUESTION_STOP


def tidy(text: str) -> str:
    """Details without the blank lines left behind when a part is taken out."""
    return re.sub(r"\n{3,}", "\n\n", text).strip()


_for_amy: ContextVar[bool] = ContextVar("brain_for_amy", default=False)
_recording: ContextVar[list | None] = ContextVar("brain_recording", default=None)


@contextmanager
def recording():
    """Collect the ids of the changes made inside, so they can be undone together later."""
    ids: list[str] = []
    token = _recording.set(ids)
    try:
        yield ids
    finally:
        _recording.reset(token)


class BrainError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@contextmanager
def as_amy():
    """Mark what runs inside as Amy's: she may use private shared knowledge (not show it off),
    changes are credited to her, and Ask before adding applies."""
    token = _for_amy.set(True)
    try:
        yield
    finally:
        _for_amy.reset(token)


def kind_of(kind: str | None) -> str:
    k = (kind or "thing").strip().lower().replace(" ", "_")[:30]
    return k or "thing"


def clean_learned(title: str, kind: str | None, details: str) -> tuple[str, str, str] | None:
    """What a chat model wants to remember, checked in code (AMY-179): a kind tag left in the
    title ("Intel Arc Pro B70 (fact):") is taken out, and anything about what the assistant said
    or what the person merely asked is dropped. None when nothing is worth keeping."""
    title = " ".join(str(title or "").split())
    details = str(details or "").strip()
    tag = KIND_TAG.search(title)
    if tag:
        rest = title[tag.end() :].strip()
        kind = kind if kind_of(kind) in KINDS and kind else tag.group(1)
        title = title[: tag.start()]
        if rest and not details:
            details = rest
    title = title.strip().rstrip(":").strip()
    if (
        not title
        or ABOUT_CHAT.search(f"{title}\n{details}")
        or SENSITIVE.search(f"{title} {details}")
    ):
        return None
    kind = kind_of(kind)
    return title[:200], kind if kind in KINDS else "fact", details


class Brain:
    def __init__(self, db: Database, owner_name=lambda: None):
        self.directory_on = False
        self.db = db
        self.owner_name = owner_name
        self.declined: str | None = None

    def actor(self) -> Actor | None:
        a = current()
        return None if a.service or a.bot else a

    def me(self) -> str:
        """Whose personal brain this request works in."""
        a = self.actor()
        if a is None:
            return OWNER
        owner = self.owner_name()
        return OWNER if owner and owner.lower() == a.username.lower() else a.username

    def admin(self) -> bool:
        a = self.actor()
        return a is None or a.admin

    def by(self) -> str:
        """Who a change is credited to."""
        if _for_amy.get():
            return "amy"
        a = self.actor()
        return a.username if a else "you"

    def owner_label(self, owner: str) -> str:
        if owner == SHARED:
            return "shared"
        if owner == OWNER:
            return self.owner_name() or "owner"
        return owner

    def can_see(self, e: dict) -> bool:
        me = self.me()
        if e["owner"] == me:
            return True
        if e["status"] != "active":
            return e["owner"] == SHARED and self.admin()
        if e["visibility"] == "public":
            return True
        return e["owner"] == SHARED and (self.admin() or _for_amy.get())

    def can_edit(self, e: dict) -> bool:
        return e["owner"] == self.me() or (e["owner"] == SHARED and self.admin())

    def self_name(self, owner: str) -> str:
        return (self.owner_name() or "You") if owner == OWNER else owner

    def self_entry(self, owner: str | None = None, name: str | None = None) -> dict | None:
        """The entry in a brain that is its owner ("You"), made the first time it's needed: a
        person entry already called by their name (e.g. from Tasks) becomes it."""
        owner = self.me() if owner is None else owner
        if owner == SHARED:
            return None
        row = self.db.one(
            "SELECT * FROM entries WHERE owner = ? AND self_of IS NOT NULL LIMIT 1", (owner,)
        )
        if row and row["title"] == "You" and self.self_name(owner) != "You":
            self.db.update("entries", row["id"], {"title": self.self_name(owner)})
            row = self.db.entry(row["id"])
        if row:
            return row
        name = name or self.self_name(owner)
        same = self.db.one(
            "SELECT * FROM entries WHERE owner = ? AND kind = 'person' AND "
            "lower(title) IN (lower(?), lower(?))",
            (owner, name, self.self_name(owner)),
        )
        if same:
            self.db.update("entries", same["id"], {"self_of": owner})
            return self.db.entry(same["id"])
        t = now()
        row = {
            "id": new_id(),
            "owner": owner,
            "kind": "person",
            "title": name,
            "details": "",
            "visibility": "private",
            "status": "active",
            "source_app": None,
            "source_id": None,
            "source_label": None,
            "created_by": "brain",
            "created_at": t,
            "updated_at": t,
            "self_of": owner,
        }
        self.db.insert("entries", row)
        return row

    def is_self_ref(self, ref: str, owner: str | None = None) -> bool:
        owner = self.me() if owner is None else owner
        r = " ".join((ref or "").lower().split())
        return r in SELF_WORDS or r in (self.self_name(owner).lower(), owner.lower())

    def link_about_you(self, entry: dict) -> None:
        """Link a fact or preference about the person to their You entry."""
        if (
            entry["kind"] not in ABOUT_YOU
            or entry["owner"] != self.me()
            or entry["owner"] == SHARED
        ):
            return
        you = self.self_entry()
        if you and you["id"] != entry["id"]:
            try:
                self.link(entry["id"], you["id"], "about")
            except BrainError:
                return

    def link_loose(self) -> int:
        """Once (Brain 0.4): give each brain its You entry and link the facts and preferences
        Amy learned in chats, which were left floating, to it."""
        if self.db.meta("selves_v1"):
            return 0
        owners = {r["owner"] for r in self.db.rows("SELECT DISTINCT owner FROM entries")}
        linked = 0
        for owner in (owners | {OWNER}) - {SHARED}:
            you = self.self_entry(owner)
            for e in self.db.rows(
                "SELECT id FROM entries WHERE owner = ? AND source_app = 'ai-platform' AND "
                "kind IN ('fact', 'preference') AND id != ?",
                (owner, you["id"]),
            ):
                if self.db.one(
                    "SELECT 1 FROM links WHERE (from_id = ? AND to_id = ?) OR "
                    "(from_id = ? AND to_id = ?)",
                    (e["id"], you["id"], you["id"], e["id"]),
                ):
                    continue
                t = now()
                self.db.insert(
                    "links",
                    {"id": new_id(), "owner": owner, "from_id": e["id"], "to_id": you["id"],
                     "type": "about", "details": "", "since": None, "until": None,
                     "visibility": "private", "status": "active", "created_by": "brain",
                     "created_at": t, "updated_at": t},
                )  # fmt: skip
                linked += 1
        self.db.set_meta("selves_v1", "1")
        return linked

    def shown(self, e: dict) -> dict:
        return e | {
            "you": bool(e.get("self_of")),
            "owner_name": self.owner_label(e["owner"]),
            "shared": e["owner"] == SHARED,
            "mine": e["owner"] == self.me(),
            "can_edit": self.can_edit(e),
        }

    def entry(self, entry_id: str, edit: bool = False) -> dict:
        e = self.db.entry(entry_id)
        if e is None or not self.can_see(e):
            raise BrainError("No such entry.", 404)
        if edit and not self.can_edit(e):
            raise BrainError(
                "Only admins can change shared knowledge."
                if e["owner"] == SHARED
                else "That's someone else's entry; you can only read it.",
                403,
            )
        return e

    def where(self, scope: str) -> str:
        """Which owners a listing covers: mine, shared, people (others' public), or all."""
        return {"mine": "mine", "shared": "shared", "people": "people"}.get(scope, "all")

    def visible(
        self,
        q: str = "",
        kind: str | None = None,
        scope: str = "all",
        limit: int = 500,
        status: str = "active",
        near: list[str] | None = None,
    ) -> list[dict]:
        """What this person may see; with ``q``, word matches first, then ``near`` (entries
        close in meaning, from search by meaning)."""
        if q.strip():
            ids = self.db.search_ids(q, limit=2000)
            ids += [i for i in near or [] if i not in set(ids)]
            if not ids:
                return []
            marks = ",".join("?" * len(ids))
            rows = self.db.rows(f"SELECT * FROM entries WHERE id IN ({marks})", tuple(ids))  # noqa: S608
            order = {i: n for n, i in enumerate(ids)}
            rows.sort(key=lambda r: order[r["id"]])
        else:
            rows = self.db.rows("SELECT * FROM entries ORDER BY updated_at DESC LIMIT 20000")
        me = self.me()
        out = []
        for e in rows:
            if status == "proposed":
                if e["status"] != "proposed" or not self.can_edit(e):
                    continue
            elif e["status"] != "active" or not self.can_see(e):
                continue
            if kind and e["kind"] != kind:
                continue
            if scope == "mine" and e["owner"] != me:
                continue
            if scope == "shared" and e["owner"] != SHARED:
                continue
            if scope == "people" and e["owner"] in (me, SHARED):
                continue
            out.append(self.shown(e))
            if len(out) >= limit:
                break
        return out

    def links_of(self, ids: set[str]) -> list[dict]:
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        rows = self.db.rows(
            f"SELECT * FROM links WHERE from_id IN ({marks}) OR to_id IN ({marks})",  # noqa: S608
            tuple(ids) + tuple(ids),
        )
        return [r for r in rows if self.link_visible(r)]

    def link_visible(self, link: dict, cache: dict | None = None) -> bool:
        cache = cache if cache is not None else {}
        for end in (link["from_id"], link["to_id"]):
            if end not in cache:
                e = self.db.entry(end)
                cache[end] = bool(e) and self.can_see(e)
            if not cache[end]:
                return False
        return self.can_see(link)

    def graph(
        self,
        q: str = "",
        kind: str | None = None,
        scope: str = "all",
        limit: int = 1500,
        near: list[str] | None = None,
    ) -> dict:
        entries = self.visible(q, kind, scope, limit, near=near)
        ids = {e["id"] for e in entries}
        cache = {i: True for i in ids}
        links = [
            self.shown_link(lk)
            for lk in self.db.rows("SELECT * FROM links WHERE status = 'active'")
            if lk["from_id"] in ids and lk["to_id"] in ids and self.link_visible(lk, cache)
        ]
        return {
            "entries": entries,
            "links": links,
            "types": self.db.link_types(),
            "sources": self.graph_sources([e["id"] for e in entries if e["mine"]]),
        }

    def graph_sources(self, ids: list[str]) -> list[dict]:
        """The files behind this person's own entries on the map (AMY-143): one node per file,
        with the entries it fed. Others' files are never shown."""
        if not ids:
            return []
        out: dict[tuple[str, str], dict] = {}
        for chunk in range(0, len(ids), 500):
            part = ids[chunk : chunk + 500]
            marks = ",".join("?" * len(part))
            for r in self.db.rows(
                "SELECT entry_id, app, item_id, label, open FROM entry_sources "  # noqa: S608
                f"WHERE gone = 0 AND entry_id IN ({marks})",
                tuple(part),
            ):
                key = (r["app"], r["item_id"])
                node = out.setdefault(
                    key,
                    {"id": f"{r['app']}:{r['item_id']}", "app": r["app"], "item_id": r["item_id"],
                     "label": r["label"] or r["item_id"], "open": r["open"], "entries": []},
                )  # fmt: skip
                node["entries"].append(r["entry_id"])
        return list(out.values())

    def shown_link(self, link: dict) -> dict:
        return link | {
            "can_edit": self.can_edit(link),
            "owner_name": self.owner_label(link["owner"]),
        }

    def sources_of(self, entry_id: str) -> list[dict]:
        return self.db.rows(
            "SELECT app, item_id, label, open, read_at, gone FROM entry_sources "
            "WHERE entry_id = ? ORDER BY read_at DESC",
            (entry_id,),
        )

    def detail(self, entry_id: str) -> dict:
        e = self.entry(entry_id)
        links = []
        for lk in self.links_of({entry_id}):
            if lk["status"] != "active" and lk["owner"] != self.me():
                continue
            other_id = lk["to_id"] if lk["from_id"] == entry_id else lk["from_id"]
            other = self.db.entry(other_id)
            links.append(
                self.shown_link(lk)
                | {
                    "direction": "out" if lk["from_id"] == entry_id else "in",
                    "other": {"id": other["id"], "title": other["title"], "kind": other["kind"]},
                }
            )
        sources = [s | {"gone": bool(s["gone"])} for s in self.sources_of(entry_id)]
        contact = self.db.one(
            "SELECT contact_id, name, member FROM contact_links WHERE entry_id = ?", (entry_id,)
        )
        return self.shown(e) | {
            "contact": contact,
            "links": links,
            "sources": sources,
            "source_gone": bool(sources) and all(s["gone"] for s in sources),
        }

    def log(
        self,
        owner: str,
        action: str,
        item_type: str,
        item_id: str,
        summary: str,
        before: dict | None = None,
        after: dict | None = None,
    ) -> str:
        activity_id = new_id()
        kept = _recording.get()
        if kept is not None:
            kept.append(activity_id)
        self.db.insert(
            "activity",
            {
                "id": activity_id,
                "owner": owner,
                "at": now(),
                "by": self.by(),
                "action": action,
                "item_type": item_type,
                "item_id": item_id,
                "summary": summary[:300],
                "before": json.dumps(before) if before is not None else None,
                "after": json.dumps(after) if after is not None else None,
                "undone": 0,
            },
        )
        return activity_id

    def find_same(self, owner: str, title: str, kind: str) -> dict | None:
        return self.db.one(
            "SELECT * FROM entries WHERE owner = ? AND lower(title) = lower(?) AND kind = ?",
            (owner, title.strip(), kind),
        )

    def target_owner(self, shared: bool) -> str:
        if shared:
            if not self.admin():
                raise BrainError("Only admins can add shared knowledge.", 403)
            return SHARED
        return self.me()

    def add(
        self,
        title: str,
        kind: str | None = None,
        details: str = "",
        shared: bool = False,
        visibility: str = "private",
        source: dict | None = None,
        proposed: bool | None = None,
        human: bool | None = None,
    ) -> dict:
        title = (title or "").strip()[:200]
        if not title:
            raise BrainError("Give the entry a title.")
        if visibility not in VISIBILITY:
            raise BrainError("Visibility is private or public.")
        owner = self.target_owner(shared)
        kind = kind_of(kind)
        same = self.find_same(owner, title, kind)
        if same is not None:
            extra = (details or "").strip()
            if extra and extra not in same["details"]:
                merged = (same["details"] + "\n\n" + extra).strip() if same["details"] else extra
                return self.update(same["id"], {"details": merged})
            return self.shown(same)
        if proposed is None:
            proposed = _for_amy.get() and self.settings(owner).get("ask_first", False)
        t = now()
        source = source or {}
        if kind == "person" and human is None:
            human = (source.get("app") or "") in people.HUMAN_SOURCES
        row = {
            "id": new_id(),
            "owner": owner,
            "kind": kind,
            "title": title,
            "details": (details or "").strip()[:20000],
            "visibility": visibility,
            "status": "proposed" if proposed else "active",
            "source_app": source.get("app"),
            "source_id": source.get("id"),
            "source_label": source.get("label"),
            "created_by": self.by(),
            "created_at": t,
            "updated_at": t,
            "human": int(bool(human)) if kind == "person" else None,
        }
        self.db.insert("entries", row)
        verb = "proposed" if proposed else "added"
        self.log(
            owner, verb, "entry", row["id"], f"{verb.capitalize()} {kind} “{title}”", after=row
        )
        return self.shown(row)

    def update(self, entry_id: str, fields: dict, adopt: bool = True) -> dict:
        """Change an entry. A change to what an app keeps in step (Tasks) adopts the entry:
        that app's next pass leaves it alone instead of overwriting or removing it."""
        e = self.entry(entry_id, edit=True)
        changes = {}
        if "title" in fields and fields["title"] is not None:
            title = str(fields["title"]).strip()[:200]
            if not title:
                raise BrainError("Give the entry a title.")
            changes["title"] = title
        if fields.get("kind") is not None:
            changes["kind"] = kind_of(fields["kind"])
            if changes["kind"] != "person":
                changes["human"] = None
            elif e["kind"] != "person":
                changes["human"] = 0 if _for_amy.get() else 1
        if fields.get("details") is not None:
            changes["details"] = str(fields["details"]).strip()[:20000]
        if fields.get("visibility") is not None:
            if fields["visibility"] not in VISIBILITY:
                raise BrainError("Visibility is private or public.")
            changes["visibility"] = fields["visibility"]
        changes = {k: v for k, v in changes.items() if e.get(k) != v}
        if not changes:
            return self.shown(e)
        changes["updated_at"] = now()
        if adopt and e.get("source_app") and {"title", "kind", "details"} & set(changes):
            changes["source_app"] = None
            self.keep_alias(e, entry_id)
        self.db.update("entries", entry_id, changes)
        after = self.db.entry(entry_id)
        what = ", ".join(k for k in changes if k != "updated_at")
        self.log(
            e["owner"],
            "changed",
            "entry",
            entry_id,
            f"Changed {what} of “{after['title']}”",
            before=e,
            after=after,
        )
        return self.shown(after)

    def keep_alias(self, e: dict, entry_id: str) -> None:
        """Point what ``e``'s app calls it (title and kind) at ``entry_id``, so the app's next
        pass finds the entry after a rename or merge instead of making it again."""
        self.db.run(
            "INSERT OR REPLACE INTO source_aliases (owner, app, title, kind, entry_id) "
            "VALUES (?, ?, ?, ?, ?)",
            (e["owner"], e["source_app"], e["title"].lower(), e["kind"], entry_id),
        )

    def adopt_edited(self) -> int:
        """Once (Brain 0.6): adopt entries an app keeps in step that someone changed by hand
        before edits adopted them, so the next pass doesn't undo or remove the change."""
        if self.db.meta("adopted_v1"):
            return 0
        rows = self.db.rows(
            "SELECT DISTINCT e.* FROM entries e JOIN activity a ON a.item_id = e.id "
            "AND a.item_type = 'entry' AND a.action = 'changed' AND a.undone = 0 "
            "WHERE e.source_app IS NOT NULL AND a.by NOT IN (e.source_app, "
            "COALESCE(e.source_label, ''))"
        )
        for e in rows:
            self.keep_alias(e, e["id"])
            self.db.update("entries", e["id"], {"source_app": None})
        self.db.set_meta("adopted_v1", "1")
        return len(rows)

    def accept(self, entry_id: str) -> dict:
        e = self.entry(entry_id, edit=True)
        if e["status"] == "proposed":
            self.db.update("entries", entry_id, {"status": "active", "updated_at": now()})
            self.db.run(
                "UPDATE links SET status = 'active' WHERE status = 'proposed' AND "
                "(from_id = ? OR to_id = ?)",
                (entry_id, entry_id),
            )
            self.log(
                e["owner"],
                "accepted",
                "entry",
                entry_id,
                f"Accepted “{e['title']}”",
                before=e,
                after=self.db.entry(entry_id),
            )
        return self.shown(self.db.entry(entry_id))

    def forget(self, entry_id: str) -> None:
        e = self.entry(entry_id, edit=True)
        links = self.db.rows(
            "SELECT * FROM links WHERE from_id = ? OR to_id = ?", (entry_id, entry_id)
        )
        sources = self.db.rows("SELECT * FROM entry_sources WHERE entry_id = ?", (entry_id,))
        questions = self._close_about(entry_id)
        self.db.delete("entries", entry_id)
        verb = "rejected" if e["status"] == "proposed" else "forgot"
        self.log(
            e["owner"],
            verb,
            "entry",
            entry_id,
            f"{verb.capitalize()} “{e['title']}”",
            before={"entry": e, "links": links, "sources": sources, "questions": questions},
        )

    def _close_about(self, entry_id: str, only: str | None = None) -> list[dict]:
        """Skip the open questions about an entry that is going away (or, with ``only``, the
        ones whose text names it); returns them as they were, for undo."""
        rows = self.db.rows(
            "SELECT * FROM questions WHERE about = ? AND status = 'open'", (entry_id,)
        )
        if only is not None:
            rows = [q for q in rows if only.lower() in (q["text"] or "").lower()]
        for q in rows:
            self.db.update(
                "questions", q["id"], {"status": "skipped", "closed_at": now(), "reason": "gone"}
            )
        return rows

    def resolve(self, ref: str) -> dict:
        """An entry this person can see, by id or by title (exact, then a unique partial match)."""
        ref = (ref or "").strip()
        e = self.db.entry(ref)
        if e and self.can_see(e):
            return e
        found = self.visible(ref, limit=50)
        exact = [x for x in found if x["title"].lower() == ref.lower()]
        mine = [x for x in exact if x["mine"]]
        if mine or exact:
            return (mine or exact)[0]
        if len(found) == 1:
            return found[0]
        raise BrainError(
            f"No entry called “{ref}”."
            if not found
            else f"Several entries match “{ref}”: "
            + ", ".join(f"{x['title']} (id {x['id']})" for x in found[:6]),
            404,
        )

    def link(
        self,
        from_ref: str,
        to_ref: str,
        type_: str,
        details: str = "",
        since: str | None = None,
        until: str | None = None,
        visibility: str = "private",
    ) -> dict:
        a, b = self.resolve(from_ref), self.resolve(to_ref)
        if a["id"] == b["id"]:
            raise BrainError("An entry can't be linked to itself.")
        type_ = kind_of(type_ or "related")
        if visibility not in VISIBILITY:
            raise BrainError("Visibility is private or public.")
        if not self.db.one("SELECT 1 FROM link_types WHERE id = ?", (type_,)):
            label = type_.replace("_", " ")
            self.db.insert(
                "link_types", {"id": type_, "label": label, "reverse": label, "builtin": 0}
            )
        owner = (
            SHARED if a["owner"] == SHARED and b["owner"] == SHARED and self.admin() else self.me()
        )
        same = self.db.one(
            "SELECT * FROM links WHERE owner = ? AND from_id = ? AND to_id = ? AND type = ?",
            (owner, a["id"], b["id"], type_),
        )
        if same:
            return self.shown_link(same)
        proposed = _for_amy.get() and self.settings(owner).get("ask_first", False)
        t = now()
        row = {
            "id": new_id(),
            "owner": owner,
            "from_id": a["id"],
            "to_id": b["id"],
            "type": type_,
            "details": (details or "").strip()[:2000],
            "since": since,
            "until": until,
            "visibility": visibility,
            "status": "proposed" if proposed else "active",
            "created_by": self.by(),
            "created_at": t,
            "updated_at": t,
        }
        self.db.insert("links", row)
        label = type_.replace("_", " ")
        self.log(
            owner, "linked", "link", row["id"], f"“{a['title']}” {label} “{b['title']}”", after=row
        )
        return self.shown_link(row)

    def update_link(self, link_id: str, fields: dict) -> dict:
        lk = self.db.link(link_id)
        if lk is None or not self.link_visible(lk):
            raise BrainError("No such relationship.", 404)
        if not self.can_edit(lk):
            raise BrainError("You can only change your own relationships.", 403)
        changes = {
            k: fields[k]
            for k in ("type", "details", "since", "until", "visibility")
            if k in fields and fields[k] is not None
        }
        if "type" in changes:
            changes["type"] = kind_of(changes["type"])
        if changes.get("visibility", "private") not in VISIBILITY:
            raise BrainError("Visibility is private or public.")
        if changes:
            changes["updated_at"] = now()
            self.db.update("links", link_id, changes)
            self.log(
                lk["owner"],
                "changed",
                "link",
                link_id,
                "Changed a relationship",
                before=lk,
                after=self.db.link(link_id),
            )
        return self.shown_link(self.db.link(link_id))

    def unlink(self, link_id: str) -> None:
        lk = self.db.link(link_id)
        if lk is None or not self.link_visible(lk):
            raise BrainError("No such relationship.", 404)
        if not self.can_edit(lk):
            raise BrainError("You can only remove your own relationships.", 403)
        self.db.delete("links", link_id)
        self.log(lk["owner"], "unlinked", "link", link_id, "Removed a relationship", before=lk)

    def mine_or_shared(self, owner: str) -> bool:
        return owner == self.me() or (owner == SHARED and self.admin())

    def sync(
        self,
        owner: str,
        source: dict,
        entries: list[dict],
        links: list[tuple[tuple[str, str], tuple[str, str], str]],
        visibility: str = "private",
    ) -> dict:
        """Make what ``source`` (e.g. Tasks) put in one brain match ``entries`` and ``links``
        exactly: add what's new, refresh details, remove what's gone. Entries someone made
        themselves are used for links but never changed or removed. Links are
        ((title, kind), (title, kind), type)."""
        app = source["app"]
        existing = {
            (e["title"].lower(), e["kind"]): e
            for e in self.db.rows("SELECT * FROM entries WHERE owner = ?", (owner,))
        }
        aliases = {
            (r["title"], r["kind"]): r["entry_id"]
            for r in self.db.rows(
                "SELECT * FROM source_aliases WHERE owner = ? AND app = ?", (owner, app)
            )
        }
        added = changed = removed = 0
        wanted: dict[tuple[str, str], dict] = {}
        t = now()
        for item in entries:
            title = str(item["title"]).strip()[:200]
            kind = kind_of(item.get("kind"))
            details = str(item.get("details") or "").strip()[:20000]
            if not title:
                continue
            key = (title.lower(), kind)
            if item.get("self") and owner != SHARED:
                e = self.self_entry(owner, title)
                mine = e["source_app"] == app or not e["details"]
                if (mine or e["details"].startswith("Working on, in Tasks:")) and e[
                    "details"
                ] != details:
                    self.db.update("entries", e["id"], {"details": details, "updated_at": t})
                    changed += 1
                wanted[key] = e
                continue
            e = existing.get(key)
            kept = self.db.entry(aliases[key]) if e is None and key in aliases else None
            if kept is not None:
                wanted[key] = kept
                continue
            if e is None:
                e = {
                    "id": new_id(),
                    "owner": owner,
                    "kind": kind,
                    "title": title,
                    "details": details,
                    "visibility": visibility,
                    "status": "active",
                    "source_app": app,
                    "source_id": source.get("id"),
                    "source_label": source.get("label"),
                    "created_by": source.get("label") or app,
                    "created_at": t,
                    "updated_at": t,
                    "human": 1 if kind == "person" else None,
                }
                self.db.insert("entries", e)
                existing[key] = e
                added += 1
            elif e["source_app"] == app and e["details"] != details:
                self.db.update("entries", e["id"], {"details": details, "updated_at": t})
                changed += 1
            wanted[key] = e
        wanted_ids = {e["id"] for e in wanted.values()}
        for key, e in existing.items():
            if e["id"] in wanted_ids:
                continue
            if e.get("self_of"):
                stale = e["details"].startswith("Working on, in Tasks:")
                if stale and (e["source_app"] == app or e["source_app"] is None):
                    self.db.update("entries", e["id"], {"details": "", "updated_at": t})
                    changed += 1
                continue
            if e["source_app"] == app and key not in wanted:
                self.db.delete("entries", e["id"])
                removed += 1
        have = {
            (lk["from_id"], lk["to_id"], lk["type"]): lk
            for lk in self.db.rows(
                "SELECT * FROM links WHERE owner = ? AND source = ?", (owner, app)
            )
        }
        keep = set()
        for (a_title, a_kind), (b_title, b_kind), type_ in links:
            a = wanted.get((a_title.lower(), kind_of(a_kind)))
            b = wanted.get((b_title.lower(), kind_of(b_kind)))
            if a is None or b is None or a["id"] == b["id"]:
                continue
            key = (a["id"], b["id"], type_)
            keep.add(key)
            if key in have or self.db.one(
                "SELECT 1 FROM links WHERE owner = ? AND from_id = ? AND to_id = ? AND type = ?",
                (owner, *key),
            ):
                continue
            self.db.insert(
                "links",
                {
                    "id": new_id(),
                    "owner": owner,
                    "from_id": a["id"],
                    "to_id": b["id"],
                    "type": type_,
                    "details": "",
                    "since": None,
                    "until": None,
                    "visibility": visibility,
                    "status": "active",
                    "created_by": source.get("label") or app,
                    "created_at": t,
                    "updated_at": t,
                    "source": app,
                },
            )
        for key, lk in have.items():
            if key not in keep:
                self.db.delete("links", lk["id"])
        if added or changed or removed:
            counts = ((added, "added"), (changed, "updated"), (removed, "removed"))
            parts = [f"{n} {what}" for n, what in counts if n]
            label = source.get("label") or app
            self.db.insert(
                "activity",
                {
                    "id": new_id(),
                    "owner": owner,
                    "at": t,
                    "by": source.get("label") or app,
                    "action": "synced",
                    "item_type": "source",
                    "item_id": app,
                    "summary": f"Kept in step with {label}: {', '.join(parts)}",
                    "before": None,
                    "after": None,
                    "undone": 0,
                },
            )
        return {"added": added, "changed": changed, "removed": removed}

    def brief(self, e: dict) -> dict:
        """An entry as Amy gets it with a message: short, and marked when it's background
        (private shared knowledge she may use but not quote)."""
        details = e["details"]
        return {
            "id": e["id"],
            "title": e["title"],
            "kind": e["kind"],
            "details": details if len(details) <= 500 else details[:497] + "…",
            "whose": "yours" if e["owner"] == self.me() else self.owner_label(e["owner"]),
            "background": e["owner"] == SHARED and e["visibility"] == "private",
            "updated_at": e["updated_at"],
        }

    def recall(self, query: str, limit: int = 8, near: list[str] | None = None) -> dict:
        """What relates to a message: entries named in it first, then word matches, then
        ``near`` (close in meaning), plus one open question that fits it. Run it inside
        ``as_amy()`` so private shared knowledge counts."""
        out: list[dict] = []
        seen: set[str] = set()
        if query.strip():
            ids = self.db.titles_in(query) + self.db.search_any(query) + (near or [])
        else:
            ids = [
                r["id"]
                for r in self.db.rows(
                    "SELECT id FROM entries WHERE owner = ? AND status = 'active' "
                    "ORDER BY updated_at DESC LIMIT ?",
                    (self.me(), limit),
                )
            ]
        for entry_id in ids:
            if entry_id in seen or len(out) >= limit:
                continue
            seen.add(entry_id)
            e = self.db.entry(entry_id)
            if e and e["status"] == "active" and self.can_see(e):
                out.append(self.brief(e))
        kinds = Counter(
            r["kind"]
            for r in self.db.rows(
                "SELECT kind FROM entries WHERE owner IN (?, ?) AND status = 'active'",
                (self.me(), SHARED),
            )
        )
        return {
            "entries": out,
            "total": sum(kinds.values()),
            "kinds": dict(kinds.most_common()),
            "question": self.question_for(query) if query.strip() else None,
        }

    def learn(self, found: dict, source: dict | None = None) -> list[dict]:
        """Apply what Amy picked up in a chat to this person's brain. Returns the changes,
        for the chat to show: [{action, text, id}]."""
        changes: list[dict] = []
        source = source or {"app": "ai-platform", "label": "Chat"}
        for item in found.get("forget") or []:
            try:
                e = self.entry(str(item), edit=True)
                self.forget(e["id"])
                changes.append({"action": "removed", "text": e["title"], "id": e["id"]})
            except BrainError:
                continue
        for item in found.get("update") or []:
            fields = self.checked_update(item)
            if not fields:
                continue
            try:
                e = self.update(str(item.get("id") or ""), fields)
            except BrainError:
                continue
            said = fields.get("details") or ", ".join(f"{k} {v}" for k, v in fields.items())
            changes.append({"action": "updated", "text": f"{e['title']}: {said}", "id": e["id"]})
        for item in found.get("add") or []:
            clean = clean_learned(item.get("title"), item.get("kind"), item.get("details"))
            if clean is None:
                continue
            title, kind, details = clean
            if kind == "person" and people.is_bot(title):
                kind = "bot"
            elif kind == "person" and not people.looks_like_name(title):
                kind = "thing"
            if kind == "person" and (
                self.is_self_ref(title)
                or people.may_be(title, self.username_of(self.me()), self.self_name(self.me()))
            ):
                you = self.self_entry()
                if not details or you is None or details in you["details"]:
                    continue
                e = self.update(you["id"], {"details": tidy(f"{you['details']}\n\n{details}")})
                changes.append({"action": "updated", "text": f"You: {details}", "id": e["id"]})
                continue
            try:
                e = self.add(title, kind, details, source=source)
            except BrainError:
                continue
            self.link_about_you(e)
            action = "proposed" if e["status"] == "proposed" else "remembered"
            text = f"{e['title']}: {details}" if details else e["title"]
            changes.append({"action": action, "text": text, "id": e["id"]})
        for item in found.get("answered") or []:
            try:
                q = self.question(str(item.get("id") or ""))
                if q["status"] != "open":
                    continue
                self.answer(q["id"], str(item.get("answer") or ""))
            except BrainError:
                continue
            changes.append({"action": "answered", "text": q["text"], "id": q["id"]})
        for item in (found.get("questions") or [])[:3]:
            try:
                q = self.ask(
                    str(item.get("text") or ""),
                    str(item.get("topic") or ""),
                    self.about_ref(str(item.get("about") or "")),
                    why=str(item.get("why") or ""),
                    source=source,
                )
            except BrainError:
                continue
            if q:
                changes.append({"action": "asked", "text": q["text"], "id": q["id"]})
        you = None
        for item in found.get("links") or []:
            ends = [str(item.get("from") or ""), str(item.get("to") or "")]
            for i, end in enumerate(ends):
                if self.is_self_ref(end):
                    you = you or self.self_entry()
                    ends[i] = you["id"] if you else end
            try:
                lk = self.link(ends[0], ends[1], str(item.get("type") or "related"))
            except BrainError:
                continue
            a, b = self.db.entry(lk["from_id"]), self.db.entry(lk["to_id"])
            label = lk["type"].replace("_", " ")
            changes.append(
                {"action": "linked", "text": f"{a['title']} {label} {b['title']}", "id": lk["id"]}
            )
        return [c | {"text": c["text"][:300]} for c in changes]

    def checked_update(self, item: dict) -> dict:
        """A change Amy wants to make to an entry, checked like anything she learns: new
        details, and a new title or kind when the old one was wrong."""
        fields: dict = {}
        details = str(item.get("details") or "").strip()
        if details:
            if SENSITIVE.search(details) or ABOUT_CHAT.search(details):
                return {}
            fields["details"] = details
        if item.get("title") or item.get("kind"):
            e = self.db.entry(str(item.get("id") or ""))
            if e is None:
                return {}
            clean = clean_learned(
                item.get("title") or e["title"], item.get("kind") or e["kind"], "x"
            )
            if clean is None:
                return {}
            if clean[0] != e["title"]:
                fields["title"] = clean[0]
            if item.get("kind") and clean[1] != e["kind"]:
                fields["kind"] = clean[1]
        return fields

    def undo_contact(self, entry_id: str, after: dict) -> None:
        """Undo Brain adding someone to Directory: the link goes now, the contact goes on
        Directory's next sync, and Brain won't add them again unless asked."""
        e = self.db.entry(entry_id)
        owner = e["owner"] if e else after.get("owner", "")
        self.db.run("DELETE FROM contact_links WHERE entry_id = ?", (entry_id,))
        if e:
            self.not_a_contact(entry_id, owner)
        if after.get("contact_id"):
            self.to_directory(owner, "delete", after["contact_id"])

    def to_directory(
        self,
        owner: str,
        action: str,
        contact_id: str,
        payload: dict | None = None,
        brain_activity: str | None = None,
    ) -> None:
        """Something Directory must do that its next sync can't work out for itself (remove a
        contact Brain added, merge two contacts, undo a merge there)."""
        self.db.insert(
            "directory_todo",
            {
                "id": new_id(), "owner": owner, "action": action, "contact_id": contact_id,
                "at": now(), "payload": json.dumps(payload or {}),
                "brain_activity": brain_activity, "status": "pending", "result": None,
            },
        )  # fmt: skip

    def undo_contacts_of(self, entry_id: str) -> None:
        """An entry taken back takes back the Directory contact Brain added for it."""
        for c in self.db.rows(
            "SELECT * FROM activity WHERE item_id = ? AND action = 'contact_added' AND undone = 0",
            (entry_id,),
        ):
            self.undo_contact(entry_id, json.loads(c["after"] or "{}"))
            self.db.update("activity", c["id"], {"undone": 1})

    def not_a_contact(self, entry_id: str, owner: str) -> None:
        self.db.run(
            "INSERT OR IGNORE INTO no_contact (entry_id, owner, at) VALUES (?, ?, ?)",
            (entry_id, owner, now()),
        )

    def contact_wanted(self, entry_id: str) -> None:
        """Someone asked for this person to be in Directory after all."""
        e = self.entry(entry_id, edit=True)
        if e["kind"] != "person":
            raise BrainError("Only people go in Directory.")
        self.db.run("DELETE FROM no_contact WHERE entry_id = ?", (entry_id,))

    def no_contact_please(self, entry_id: str) -> None:
        """This person isn't someone to keep in Directory (a character, a public figure): unlink
        them, and take out the contact if Brain is the one who added it."""
        e = self.entry(entry_id, edit=True)
        self.undo_contacts_of(entry_id)
        self.db.run("DELETE FROM contact_links WHERE entry_id = ?", (entry_id,))
        self.not_a_contact(entry_id, e["owner"])

    def _restore_around(self, before: dict) -> None:
        """Bring back an entry's links, sources, questions and others' details, after the
        entry itself is back (undo of forget, forget everything about, merge)."""
        for lk in before.get("links", []):
            ends = all(self.db.entry(x) for x in (lk["from_id"], lk["to_id"]))
            if not ends:
                continue
            if self.db.link(lk["id"]):
                self.db.update("links", lk["id"], {k: v for k, v in lk.items() if k != "id"})
            else:
                self.db.insert("links", lk)
        for src in before.get("sources", []):
            self.db.run(
                "INSERT OR REPLACE INTO entry_sources (entry_id, app, item_id, label, open, text, "
                "read_at, gone, checked_at) VALUES (:entry_id, :app, :item_id, :label, :open, "
                ":text, :read_at, :gone, :checked_at)",
                src,
            )
        for q in before.get("questions", []):
            if self.db.one("SELECT 1 FROM questions WHERE id = ?", (q["id"],)):
                self.db.update("questions", q["id"], {k: v for k, v in q.items() if k != "id"})
            else:
                self.db.insert("questions", q)
        for other in before.get("others", []):
            if self.db.entry(other["id"]):
                self.db.update(
                    "entries", other["id"], {"details": other["details"], "updated_at": now()}
                )

    def record_source(self, entry_id: str, source: dict, text: str) -> None:
        self.db.run(
            "INSERT INTO entry_sources (entry_id, app, item_id, label, open, text, read_at, gone) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 0) ON CONFLICT(entry_id, app, item_id) DO UPDATE SET "
            "label = excluded.label, open = excluded.open, text = excluded.text, "
            "read_at = excluded.read_at, gone = 0",
            (entry_id, source["app"], str(source["id"]), source.get("label"), source.get("open"),
             text, now()),
        )  # fmt: skip

    def read_file(self, found: dict, source: dict, asks: bool = True) -> int:
        """Apply what was read in one file (``source``: app, id, label, open) to this person's
        brain, replacing what the same file said last time (AMY-149). Returns entries added.
        A name the file calls a person only adds to someone already known (or to You); a new
        one is a question instead, asked only when ``asks`` (AMY-253)."""
        app, item = source["app"], str(source["id"])
        me = self.me()
        before = {
            r["entry_id"]: r
            for r in self.db.rows(
                "SELECT s.* FROM entry_sources s JOIN entries e ON e.id = s.entry_id "
                "WHERE s.app = ? AND s.item_id = ? AND e.owner = ?",
                (app, item, me),
            )
        }
        added = 0
        touched: set[str] = set()
        titles: set[str] = set()
        called: dict[str, str] = {}
        for item_found in found.get("entries", [])[:15]:
            title = str(item_found.get("title") or "").strip()[:200]
            details = str(item_found.get("details") or "").strip()[:2000]
            if not title or SENSITIVE.search(f"{title} {details}"):
                continue
            kind = kind_of(item_found.get("kind"))
            if kind == "person":
                verdict, known = self.person_named(me, title)
                if verdict == "ask" and asks:
                    self.ask_if_person(me, title, details, source)
                if known is None:
                    continue
                called[title.lower()] = known["title"]
                if known.get("self_of"):
                    self.record_source(known["id"], source, "")
                    touched.add(known["id"])
                    titles.add(known["title"].lower())
                    continue
                title = known["title"]
            same = self.find_same(me, title, kind)
            try:
                if same is None:
                    entry = self.add(title, kind, details, source=source)
                    added += 1
                else:
                    entry = same
                    old = before.get(same["id"])
                    text = same["details"]
                    if old and old["text"] and old["text"] in text:
                        new = tidy(text.replace(old["text"], details, 1))
                    elif details and details not in text:
                        new = tidy(f"{text}\n\n{details}")
                    else:
                        new = text
                    if new != text:
                        self.update(same["id"], {"details": new}, adopt=False)
            except BrainError:
                continue
            self.record_source(entry["id"], source, details)
            touched.add(entry["id"])
            titles.add(title.lower())
        for entry_id, old in before.items():
            if entry_id in touched:
                continue
            self.db.run(
                "DELETE FROM entry_sources WHERE entry_id = ? AND app = ? AND item_id = ?",
                (entry_id, app, item),
            )
            e = self.db.entry(entry_id)
            if e is None:
                continue
            if old["text"] and old["text"] in e["details"]:
                self.update(
                    entry_id,
                    {"details": tidy(e["details"].replace(old["text"], "", 1))},
                    adopt=False,
                )
                e = self.db.entry(entry_id)
            others = self.db.one("SELECT 1 FROM entry_sources WHERE entry_id = ?", (entry_id,))
            made_here = e["source_app"] == app and e["source_id"] == item
            if not others and made_here and e["created_by"] == "amy" and not e["details"]:
                self.forget(entry_id)
        link_source = f"{app}:{item}"
        old_links = self.db.rows(
            "SELECT * FROM links WHERE owner = ? AND source = ?", (me, link_source)
        )
        kept: set[str] = set()
        for lk in found.get("links", [])[:15]:
            a, b = str(lk.get("from") or ""), str(lk.get("to") or "")
            a = called.get(a.strip().lower(), a)
            b = called.get(b.strip().lower(), b)
            if a.strip().lower() not in titles and b.strip().lower() not in titles:
                continue
            try:
                made = self.link(
                    a, b, str(lk.get("type") or "related"), str(lk.get("details") or "")
                )
            except BrainError:
                continue
            kept.add(made["id"])
            row = self.db.link(made["id"])
            if row and row["source"] is None and row["created_by"] == "amy" and row["owner"] == me:
                self.db.update("links", made["id"], {"source": link_source})
        for lk in old_links:
            if lk["id"] not in kept:
                self.db.delete("links", lk["id"])
        return added

    def username_of(self, owner: str) -> str:
        return (self.owner_name() or "") if owner == OWNER else owner

    def person_named(self, owner: str, title: str) -> tuple[str, dict | None]:
        """What a name a document calls a person is, for this brain (AMY-253): "self" (the
        owner, or a guess at their name), "known" (someone already in it), "ask" (a new name:
        ask whether they're a real person) or "drop" (no person at all: "M3", a bot, or a
        name they said isn't a person)."""
        if self.is_self_ref(title, owner) or people.may_be(
            title, self.username_of(owner), self.self_name(owner)
        ):
            you = self.self_entry(owner)
            return ("self", you) if you else ("drop", None)
        if not people.looks_like_name(title) or people.is_bot(title):
            return "drop", None
        if self.db.one("SELECT 1 FROM not_people WHERE owner = ? AND name = ?", (owner, title)):
            return "drop", None
        same = self.find_same(owner, title, "person")
        if same is not None:
            return "known", same
        return "ask", None

    def ask_if_person(self, owner: str, title: str, details: str, source: dict) -> dict | None:
        """Ask whether a name read in a document is a real person the owner knows; a yes
        adds them (with what the document said), a no keeps Brain from asking again."""
        label = source.get("label") or "A document"
        return self.ask(
            f"Is {title} a real person you know?",
            "people",
            why=f"{label} mentions {title}. Only real people go in your brain and Directory.",
            owner=owner,
            subject={"title": title, "kind": "person", "check": "person",
                     "details": details[:1000]},
            source=source,
        )  # fmt: skip

    def not_a_person(
        self, entry_id: str, kind: str | None = None, from_directory: str | None = None
    ) -> dict:
        """Someone or something that isn't a person at all (a character, a code name, a
        milestone): it becomes ``kind`` (character, thing, topic, project...), or is forgotten
        when ``kind`` is None; Brain takes out the Directory contact it added for it, and won't
        take that name for a person again. One undo puts it all back."""
        e = self.entry(entry_id, edit=True)
        if e.get("self_of"):
            raise BrainError("This is you. Merge a wrong name into you instead.")
        if e["kind"] != "person":
            raise BrainError("It isn't a person entry.")
        new_kind = kind_of(kind) if kind else None
        if new_kind == "person" or (new_kind and new_kind not in KINDS):
            raise BrainError(f"Make it one of {', '.join(k for k in KINDS if k != 'person')}.")
        link = self.db.one("SELECT * FROM contact_links WHERE entry_id = ?", (entry_id,))
        added = self.db.one(
            "SELECT * FROM activity WHERE item_id = ? AND action = 'contact_added' AND undone = 0 "
            "ORDER BY at DESC LIMIT 1",
            (entry_id,),
        )
        contact_id = json.loads(added["after"] or "{}").get("contact_id") if added else None
        todo = None
        if contact_id and not from_directory:
            todo = new_id()
            self.db.insert(
                "directory_todo",
                {"id": todo, "owner": e["owner"], "action": "delete", "contact_id": contact_id,
                 "at": now(), "payload": json.dumps({"not_person": True}),
                 "brain_activity": None, "status": "pending", "result": None},
            )  # fmt: skip
            self.db.update("activity", added["id"], {"undone": 1})
        self.db.run("DELETE FROM contact_links WHERE entry_id = ?", (entry_id,))
        self.db.run(
            "INSERT OR IGNORE INTO not_people (owner, name, at) VALUES (?, ?, ?)",
            (e["owner"], e["title"], now()),
        )
        links = self.db.rows(
            "SELECT * FROM links WHERE from_id = ? OR to_id = ?", (entry_id, entry_id)
        )
        sources = self.db.rows("SELECT * FROM entry_sources WHERE entry_id = ?", (entry_id,))
        questions = self._close_about(entry_id)
        if new_kind:
            self.db.update(
                "entries", entry_id, {"kind": new_kind, "human": None, "updated_at": now()}
            )
            what = f"“{e['title']}” isn't a person: now a {new_kind}"
        else:
            self.db.delete("entries", entry_id)
            what = f"“{e['title']}” isn't a person: forgot it"
        self.log(
            e["owner"], "not_person", "entry", entry_id, what,
            before={"entry": e, "link": link, "links": links, "sources": sources,
                    "questions": questions,
                    "contact_activity": added["id"] if added else None, "todo": todo,
                    "from_directory": from_directory},
        )  # fmt: skip
        return {"entry": self.shown(self.db.entry(entry_id)) if new_kind else None}

    def _undo_not_person(self, before: dict) -> None:
        e = before["entry"]
        if self.db.entry(e["id"]):
            self.db.update("entries", e["id"], {k: v for k, v in e.items() if k != "id"})
            self._restore_around({"questions": before.get("questions", [])})
        else:
            self.db.insert("entries", e)
            self._restore_around(before)
        self.db.run("DELETE FROM not_people WHERE owner = ? AND name = ?", (e["owner"], e["title"]))
        todo = self.db.one("SELECT * FROM directory_todo WHERE id = ?", (before.get("todo") or "",))
        if todo is not None and (todo["status"] or "pending") == "pending":
            self.db.run("DELETE FROM directory_todo WHERE id = ?", (todo["id"],))
        elif todo is not None and todo["status"] == "done" and todo["result"]:
            self.to_directory(e["owner"], "undo", todo["contact_id"], {"activity": todo["result"]})
            self.db.run("UPDATE directory_todo SET status = 'undone' WHERE id = ?", (todo["id"],))
        if before.get("from_directory") and before.get("link"):
            self.to_directory(
                e["owner"], "undo", before["link"]["contact_id"],
                {"activity": before["from_directory"]},
            )  # fmt: skip
        if before.get("contact_activity"):
            self.db.update("activity", before["contact_activity"], {"undone": 0})
        link = before.get("link")
        if link and not self.db.one(
            "SELECT 1 FROM contact_links WHERE entry_id = ?", (link["entry_id"],)
        ):
            self.db.insert("contact_links", link)

    def real_person(self, entry_id: str) -> dict:
        """Someone Brain only read about is a real person the owner knows: they can go to
        Directory now. Undoable."""
        e = self.entry(entry_id, edit=True)
        if e["kind"] != "person":
            raise BrainError("Only a person entry can be a real person.")
        if e.get("human"):
            return self.shown(e)
        self.db.update("entries", entry_id, {"human": 1, "updated_at": now()})
        self.db.run("DELETE FROM not_people WHERE owner = ? AND name = ?", (e["owner"], e["title"]))
        after = self.db.entry(entry_id)
        self.log(
            e["owner"], "changed", "entry", entry_id, f"“{e['title']}” is a real person",
            before=e, after=after,
        )  # fmt: skip
        return self.shown(after)

    def review_people(self) -> list[dict]:
        """People in this brain that may not be people (AMY-253), each with why and what
        Brain suggests: "you" (a guess at the owner's own name: merge into You), "bot" (an
        account, not a person), "not_person" (not a name at all) or "unconfirmed" (only read
        in a document: is this a real person?). Changes nothing."""
        me = self.me()
        you = self.self_entry(me) if me != SHARED else None
        user, own = self.username_of(me), self.self_name(me)
        out = []
        for e in self.db.rows(
            "SELECT * FROM entries WHERE owner = ? AND kind = 'person' AND status = 'active' "
            "AND self_of IS NULL ORDER BY title COLLATE NOCASE",
            (me,),
        ):
            guessed = not e.get("human")
            if people.may_be(e["title"], user, own, loose=guessed):
                why, suggest = f"looks like a guess at your own name ({own})", "you"
            elif people.is_bot(e["title"]):
                why, suggest = "a bot or service account, not a person", "bot"
            elif not people.looks_like_name(e["title"]):
                why, suggest = "doesn't look like a person's name", "not_person"
            elif guessed:
                label = e.get("source_label") or "a document"
                why, suggest = f"only read about in {label}", "unconfirmed"
            else:
                continue
            contact = self.db.one(
                "SELECT contact_id FROM contact_links WHERE entry_id = ?", (e["id"],)
            )
            out.append({"id": e["id"], "title": e["title"], "why": why, "suggest": suggest,
                        "source": e.get("source_label") or "", "in_directory": bool(contact),
                        "you": you["id"] if you and suggest == "you" else None})  # fmt: skip
        return out

    def mark_gone(self, app: str, item_id: str) -> int:
        """A file is no longer there: flag what it contributed. Returns rows flagged."""
        return self.db.run(
            "UPDATE entry_sources SET gone = 1, checked_at = ? WHERE app = ? AND item_id = ?",
            (now(), app, item_id),
        )

    def to_check(self, app: str, limit: int = 30) -> list[str]:
        """Files of ``app`` that fed entries, least recently checked first."""
        rows = self.db.rows(
            "SELECT item_id, MIN(COALESCE(checked_at, 0)) AS c FROM entry_sources "
            "WHERE app = ? AND gone = 0 GROUP BY item_id ORDER BY c LIMIT ?",
            (app, limit),
        )
        return [r["item_id"] for r in rows]

    def mark_checked(self, app: str, item_id: str) -> None:
        self.db.run(
            "UPDATE entry_sources SET checked_at = ? WHERE app = ? AND item_id = ?",
            (now(), app, item_id),
        )

    def merge(
        self,
        merged_id: str,
        keep_id: str,
        also_called: bool | None = None,
        keep_details: bool = True,
    ) -> dict:
        """Fold ``merged_id`` into ``keep_id`` (AMY-150): details combined, links and
        questions moved over, duplicates and self-links dropped. Undoable from Activity.
        ``also_called`` notes the merged name ("Also called …"); by default it isn't for a
        name Brain only guessed (a person never confirmed), so made-up names don't stick.
        ``keep_details`` False drops what the merged entry said (made-up facts) and keeps
        only its links and sources."""
        if merged_id == keep_id:
            raise BrainError("Pick another entry to merge into.")
        gone, keep = self.entry(merged_id, edit=True), self.entry(keep_id, edit=True)
        if gone["owner"] != keep["owner"]:
            raise BrainError("Only entries in the same brain can be merged.")
        links = self.db.rows(
            "SELECT * FROM links WHERE from_id = ? OR to_id = ?", (merged_id, merged_id)
        )
        questions = self.db.rows("SELECT * FROM questions WHERE about = ?", (merged_id,))
        self._close_about(merged_id, only=gone["title"])
        sources = self.db.rows("SELECT * FROM entry_sources WHERE entry_id = ?", (merged_id,))
        keep_links = self.db.rows(
            "SELECT * FROM links WHERE from_id = ? OR to_id = ?", (keep_id, keep_id)
        )
        have = {(lk["from_id"], lk["to_id"], lk["type"]) for lk in keep_links}
        for lk in links:
            a = keep_id if lk["from_id"] == merged_id else lk["from_id"]
            b = keep_id if lk["to_id"] == merged_id else lk["to_id"]
            if a == b or (a, b, lk["type"]) in have:
                self.db.delete("links", lk["id"])
                continue
            have.add((a, b, lk["type"]))
            self.db.update("links", lk["id"], {"from_id": a, "to_id": b, "updated_at": now()})
        self.db.run("UPDATE questions SET about = ? WHERE about = ?", (keep_id, merged_id))
        moved = []
        for src in sources:
            if self.db.one(
                "SELECT 1 FROM entry_sources WHERE entry_id = ? AND app = ? AND item_id = ?",
                (keep_id, src["app"], src["item_id"]),
            ):
                continue
            moved.append([src["app"], src["item_id"]])
            self.db.run(
                "INSERT OR IGNORE INTO entry_sources (entry_id, app, item_id, label, open, text, "
                "read_at, gone, checked_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (keep_id, src["app"], src["item_id"], src["label"], src["open"], src["text"],
                 src["read_at"], src["gone"], src["checked_at"]),
            )  # fmt: skip
        extra = gone["details"].strip() if keep_details else ""
        details = keep["details"]
        if extra and extra not in details:
            details = tidy(f"{details}\n\n{extra}")
        if also_called is None:
            also_called = not (gone["kind"] == "person" and not gone.get("human"))
        aka = f"Also called {gone['title']}."
        if also_called and gone["title"].lower() != keep["title"].lower() and aka not in details:
            details = tidy(f"{details}\n\n{aka}")
        contacts, contact_note = self._merge_contacts(gone, keep)
        moved_self = bool(gone.get("self_of")) and not keep.get("self_of")
        fields = {"details": details[:20000], "updated_at": now()}
        if keep["kind"] == "person" and gone.get("human") and not keep.get("human"):
            fields["human"] = 1
        self.db.update(
            "entries", keep_id, fields | ({"self_of": gone["self_of"]} if moved_self else {})
        )
        alias = None
        if gone["source_app"]:
            alias = [gone["owner"], gone["source_app"], gone["title"].lower(), gone["kind"]]
            self.keep_alias(gone, keep_id)
        self.db.run(
            "UPDATE source_aliases SET entry_id = ? WHERE entry_id = ?", (keep_id, merged_id)
        )
        self.db.delete("entries", merged_id)
        self.db.run(
            "DELETE FROM not_duplicates WHERE a IN (?, ?) AND b IN (?, ?)",
            (merged_id, keep_id, merged_id, keep_id),
        )
        activity_id = self.log(
            keep["owner"],
            "merged",
            "entry",
            merged_id,
            f"Merged “{gone['title']}” into “{keep['title']}”{contact_note}",
            before={
                "entry": gone,
                "keep": keep,
                "links": links,
                "questions": questions,
                "sources": sources,
                "moved_sources": moved,
                "alias": alias,
                "contacts": contacts,
            },
        )
        op = contacts.get("merge")
        if op:
            self.to_directory(
                keep["owner"], "merge", op["from"], {"into": op["into"]}, brain_activity=activity_id
            )
        drop = contacts.get("drop")
        if drop:
            self.db.insert(
                "directory_todo",
                {"id": new_id(), "owner": keep["owner"], "action": "delete",
                 "contact_id": drop["contact_id"], "at": now(),
                 "payload": json.dumps({"not_person": True}), "brain_activity": activity_id,
                 "status": "pending", "result": None},
            )  # fmt: skip
        return self.detail(keep_id)

    def _merge_contacts(self, gone: dict, keep: dict) -> tuple[dict, str]:
        """The Directory side of merging two people: the kept entry keeps a contact, and when
        each had its own contact, Directory merges them too (Directory's own merge, so it shows
        in Directory's Activity; undoing the merge here undoes it there)."""
        rows = {
            r["entry_id"]: r
            for r in self.db.rows(
                "SELECT * FROM contact_links WHERE entry_id IN (?, ?)", (gone["id"], keep["id"])
            )
        }
        g, k = rows.get(gone["id"]), rows.get(keep["id"])
        out = {"gone": g, "keep": k}
        if g is None:
            return out, ""
        made = self.db.one(
            "SELECT * FROM activity WHERE item_id = ? AND action = 'contact_added' AND undone = 0",
            (gone["id"],),
        )
        if made is not None and not gone.get("human") and gone["kind"] == "person":
            self.db.update("activity", made["id"], {"undone": 1})
            out["drop"] = {"contact_id": g["contact_id"], "activity": made["id"]}
            return out, " (and took out the contact Brain had added for it)"
        if k is None:
            self.db.run(
                "UPDATE contact_links SET entry_id = ? WHERE entry_id = ?", (keep["id"], gone["id"])
            )
            return out, ""
        if g["contact_id"] == k["contact_id"] or keep["owner"] == SHARED:
            return out, ""
        source, into = (k, g) if g["member"] and not k["member"] else (g, k)
        if source["member"]:
            return out, ""
        if into is g:
            self.db.run(
                "UPDATE contact_links SET contact_id = ?, name = ?, member = ? WHERE entry_id = ?",
                (g["contact_id"], g["name"], g["member"], keep["id"]),
            )
        out["merge"] = {"from": source["contact_id"], "into": into["contact_id"]}
        return out, " (and their contacts in Directory)"

    def _undo_merge(self, before: dict, activity_id: str | None = None) -> None:
        keep = before["keep"]
        if self.db.entry(before["entry"]["id"]):
            raise BrainError("It's already back.")
        if self.db.entry(keep["id"]) is None:
            raise BrainError("The entry it was merged into is gone, so this can't be undone.")
        if before.get("alias"):
            self.db.run(
                "DELETE FROM source_aliases WHERE owner = ? AND app = ? AND title = ? AND kind = ?",
                tuple(before["alias"]),
            )
        self.db.insert("entries", before["entry"])
        self.db.update("entries", keep["id"], {k: v for k, v in keep.items() if k != "id"})
        for app, item in before.get("moved_sources", []):
            self.db.run(
                "DELETE FROM entry_sources WHERE entry_id = ? AND app = ? AND item_id = ?",
                (keep["id"], app, item),
            )
        self._restore_around(before)
        self._unmerge_contacts(before.get("contacts") or {}, keep, activity_id)

    def _unmerge_contacts(self, contacts: dict, keep: dict, activity_id: str | None) -> None:
        """Put both entries' contact links back, and undo the merge in Directory: drop it if
        Directory hasn't done it yet, or ask Directory to undo it."""
        owner = keep["owner"]
        cols = ("entry_id", "owner", "contact_id", "name", "member", "linked_at", "title")
        if contacts.get("keep") is None:
            self.db.run("DELETE FROM contact_links WHERE entry_id = ?", (keep["id"],))
        for side in ("keep", "gone"):
            row = contacts.get(side)
            if row and self.db.entry(row["entry_id"]):
                self.db.run(
                    "INSERT OR REPLACE INTO contact_links (entry_id, owner, contact_id, name, "
                    "member, linked_at, title) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    tuple(row.get(c) for c in cols),
                )
        if not activity_id:
            return
        if contacts.get("drop"):
            self.db.update("activity", contacts["drop"]["activity"], {"undone": 0})
            gone_todo = self.db.one(
                "SELECT * FROM directory_todo WHERE brain_activity = ? AND action = 'delete'",
                (activity_id,),
            )
            if gone_todo and (gone_todo["status"] or "pending") == "pending":
                self.db.run("DELETE FROM directory_todo WHERE id = ?", (gone_todo["id"],))
            elif gone_todo and gone_todo["status"] == "done" and gone_todo["result"]:
                self.to_directory(owner, "undo", gone_todo["contact_id"],
                                  {"activity": gone_todo["result"]})  # fmt: skip
            return
        op = self.db.one(
            "SELECT * FROM directory_todo WHERE brain_activity = ? AND action = 'merge'",
            (activity_id,),
        )
        if op is None:
            return
        if (op["status"] or "pending") == "pending":
            self.db.run("DELETE FROM directory_todo WHERE id = ?", (op["id"],))
        elif op["status"] == "done" and op["result"]:
            self.to_directory(owner, "undo", op["contact_id"], {"activity": op["result"]})
            self.db.run("UPDATE directory_todo SET status = 'undone' WHERE id = ?", (op["id"],))

    def duplicates(self, limit: int = 50) -> list[dict]:
        """Pairs of entries in one brain that look like the same thing (same kind, and one
        title contains the other or they share all words), not marked "not the same"."""
        me = self.me()
        owners = (me, SHARED) if self.admin() else (me,)
        marks = ",".join("?" * len(owners))
        rows = self.db.rows(
            f"SELECT id, owner, kind, title FROM entries WHERE owner IN ({marks}) "  # noqa: S608
            "AND status = 'active'",
            owners,
        )
        dismissed = {
            (r["a"], r["b"])
            for r in self.db.rows(
                f"SELECT a, b FROM not_duplicates WHERE owner IN ({marks})",  # noqa: S608
                owners,
            )
        }
        index: dict[tuple[str, str, str], list[dict]] = {}
        for r in rows:
            r["words"] = words(r["title"]) or {r["title"].lower()}
            for w in r["words"]:
                index.setdefault((r["owner"], r["kind"], w), []).append(r)
        pairs: dict[tuple[str, str], tuple[dict, dict]] = {}
        for bucket in index.values():
            if len(bucket) > 200:
                continue
            for i, a in enumerate(bucket):
                for b in bucket[i + 1 :]:
                    key = tuple(sorted((a["id"], b["id"])))
                    if key in pairs or key in dismissed:
                        continue
                    ta, tb = a["title"].lower(), b["title"].lower()
                    if ta in tb or tb in ta or a["words"] == b["words"]:
                        pairs[key] = (a, b)
        you = self.self_entry(me) if me != SHARED else None
        if you is not None:
            user, own = self.username_of(me), self.self_name(me)
            for r in self.db.rows(
                "SELECT id, owner, kind, title, human FROM entries WHERE owner = ? AND "
                "kind = 'person' AND status = 'active' AND self_of IS NULL",
                (me,),
            ):
                key = tuple(sorted((r["id"], you["id"])))
                if key in dismissed or key in pairs:
                    continue
                if people.may_be(r["title"], user, own, loose=not r.get("human")):
                    pairs[key] = (you, r)
        out = []
        for a, b in list(pairs.values())[:limit]:
            item = {
                "a": {"id": a["id"], "title": a["title"], "kind": a["kind"]},
                "b": {"id": b["id"], "title": b["title"], "kind": b["kind"]},
            }
            if you is not None and you["id"] in (a["id"], b["id"]):
                item["why"] = "may be you"
                item["a"]["you"] = a["id"] == you["id"]
                item["b"]["you"] = b["id"] == you["id"]
            out.append(item)
        return out

    def not_duplicate(self, a_id: str, b_id: str) -> None:
        a, b = self.entry(a_id, edit=True), self.entry(b_id, edit=True)
        first, second = sorted((a["id"], b["id"]))
        self.db.run(
            "INSERT OR IGNORE INTO not_duplicates (owner, a, b) VALUES (?, ?, ?)",
            (a["owner"], first, second),
        )

    def relate(self, a_id: str, b_id: str, type_: str) -> dict:
        """A possible duplicate that is really two related things: link them instead. Two
        people can also be related as family, partners, friends or colleagues, which their
        Directory contacts then show too."""
        a, b = self.entry(a_id, edit=True), self.entry(b_id, edit=True)
        people = a["kind"] == "person" and b["kind"] == "person"
        allowed = ("part_of", "related") + (PEOPLE_LINKS if people else ())
        if type_ not in allowed:
            raise BrainError(f"Relate them as {', '.join(allowed)}.")
        lk = self.link(a["id"], b["id"], type_)
        self.not_duplicate(a["id"], b["id"])
        return lk

    def forget_about(self, entry_id: str) -> dict:
        """Forget an entry with all its links, the questions about it, and the lines that
        mention it in this person's other entries (AMY-153). One undo restores it all."""
        e = self.entry(entry_id, edit=True)
        links = self.db.rows(
            "SELECT * FROM links WHERE from_id = ? OR to_id = ?", (entry_id, entry_id)
        )
        sources = self.db.rows("SELECT * FROM entry_sources WHERE entry_id = ?", (entry_id,))
        name = e["title"].lower()
        questions = [
            q
            for q in self.db.rows("SELECT * FROM questions WHERE owner = ?", (e["owner"],))
            if q["about"] == entry_id or name in q["text"].lower()
        ]
        others = []
        for o in self.db.rows(
            "SELECT * FROM entries WHERE owner = ? AND id != ? AND instr(lower(details), ?) > 0",
            (e["owner"], entry_id, name),
        ):
            kept = [ln for ln in o["details"].split("\n") if name not in ln.lower()]
            others.append({"id": o["id"], "details": o["details"]})
            self.db.update(
                "entries", o["id"], {"details": tidy("\n".join(kept)), "updated_at": now()}
            )
        for q in questions:
            self.db.delete("questions", q["id"])
        self.db.delete("entries", entry_id)
        self.log(
            e["owner"],
            "forgot_all",
            "entry",
            entry_id,
            f"Forgot everything about “{e['title']}”",
            before={"entry": e, "links": links, "sources": sources, "questions": questions,
                    "others": others},
        )  # fmt: skip
        return {"forgot": e["title"], "links": len(links), "questions": len(questions),
                "mentions": len(others)}  # fmt: skip

    def export(self) -> dict:
        """This person's own brain as JSON (Download my brain, AMY-153)."""
        me = self.me()
        return {
            "app": "brain",
            "owner": self.owner_label(me),
            "exported_at": now(),
            "entries": self.db.rows("SELECT * FROM entries WHERE owner = ?", (me,)),
            "links": self.db.rows("SELECT * FROM links WHERE owner = ?", (me,)),
            "sources": self.db.rows(
                "SELECT s.* FROM entry_sources s JOIN entries e ON e.id = s.entry_id "
                "WHERE e.owner = ?",
                (me,),
            ),
            "questions": self.db.rows("SELECT * FROM questions WHERE owner = ?", (me,)),
            "muted_topics": self.muted(),
            "activity": self.db.rows(
                "SELECT id, at, by, action, item_type, item_id, summary, undone FROM activity "
                "WHERE owner = ? ORDER BY at",
                (me,),
            ),
            "settings": self.settings(),
        }

    def delete_person(self, username: str) -> dict:
        """The hub deleted this account: remove their brain (shared knowledge they added
        stays). Called by the hub's account-deleted event."""
        owner_name = self.owner_name()
        owner = OWNER if owner_name and owner_name.lower() == username.lower() else username
        if owner == SHARED:
            return {"entries": 0}
        n = self.db.run("DELETE FROM entries WHERE owner = ?", (owner,))
        for table in ("links", "questions", "activity", "muted_topics", "not_duplicates"):
            self.db.run(f"DELETE FROM {table} WHERE owner = ?", (owner,))  # noqa: S608
        self.db.run("DELETE FROM person_settings WHERE owner = ?", (owner,))
        return {"entries": n}

    def search(self, q: str, limit: int = 20, near: list[str] | None = None) -> list[dict]:
        """For Home's search (AMY-142): entries this person may browse, with a snippet."""
        out = []
        found = self.visible(q, limit=limit, near=near)
        ids = [e["id"] for e in found if e["kind"] == "person"]
        marks = ",".join("?" * len(ids))
        pictured = {
            r["entry_id"]
            for r in (
                self.db.rows(
                    f"SELECT entry_id FROM contact_links WHERE entry_id IN ({marks})",  # noqa: S608
                    tuple(ids),
                )
                if ids
                else []
            )
        }
        for e in found:
            flat = " ".join(e["details"].split())
            out.append(
                {
                    "id": e["id"],
                    "title": e["title"],
                    "kind": e["kind"],
                    "snippet": flat[:160] + ("…" if len(flat) > 160 else ""),
                    "whose": "yours" if e["mine"] else e["owner_name"],
                    "open": f"/e/{e['id']}",
                    "updated_at": e["updated_at"],
                    "image": f"/api/entries/{e['id']}/face/small" if e["id"] in pictured else "",
                }
            )
        return out

    def my_day(self, limit: int = 3) -> dict:
        """Home's My day card (AMY-236): pairs that may be the same thing, to merge, relate or
        mark as different in Brain. No card when there's nothing to review."""
        pairs = self.duplicates()
        items = [
            {"id": f"{p['a']['id']}:{p['b']['id']}", "kind": "duplicate", "badge": "Review",
             "title": f"{p['a']['title']} and {p['b']['title']}",
             "snippet": "May be the same " + p["a"]["kind"], "open": "/"}
            for p in pairs[:limit]
        ]  # fmt: skip
        if not items:
            return {"app": "Brain", "cards": []}
        card = {"id": "duplicates", "title": "Maybe the same", "items": items,
                "more": max(0, len(pairs) - limit), "open": "/"}  # fmt: skip
        return {"app": "Brain", "cards": [card]}

    def question_for(self, message: str) -> dict | None:
        """At most one open question that fits what the message is about (AMY-152): its topic
        is mentioned, or it shares two meaningful words with the message."""
        said = words(message)
        if not said:
            return None
        muted = set(self.muted())
        best, best_score = None, 0
        for q in self.questions():
            if q["topic"] and q["topic"] in muted:
                continue
            topic = words(q["topic"])
            score = (3 if topic and topic <= said else 0) + len(words(q["text"]) & said)
            if q["about"]:
                about = self.db.entry(q["about"])
                if about and about["title"].lower() in message.lower():
                    score += 3
            if score >= 2 and score > best_score:
                best, best_score = q, score
        return {"id": best["id"], "text": best["text"], "topic": best["topic"]} if best else None

    def import_memories(self, memories: list[dict]) -> int:
        """The AI Platform's old Memory facts, moved into this person's brain."""
        source = {"app": "ai-platform", "id": "memory", "label": "Chat memory"}
        n = 0
        for m in memories:
            text = " ".join(str(m.get("text") or "").split())
            if len(text) < 3 or SENSITIVE.search(text):
                continue
            title = text if len(text) <= 80 else text[:79].rsplit(" ", 1)[0] + "…"
            kind = "preference" if m.get("category") == "preferences" else "fact"
            e = self.add(title, kind, text if title != text else "", source=source, proposed=False)
            self.link_about_you(e)
            n += 1
        return n

    def activity(self, limit: int = 100) -> list[dict]:
        rows = self.db.rows(
            "SELECT id, owner, at, by, action, item_type, item_id, summary, undone FROM activity "
            "WHERE owner IN (?, ?) ORDER BY at DESC LIMIT ?",
            (self.me(), SHARED if self.admin() else "\0", limit),
        )
        return [r | {"shared": r["owner"] == SHARED, "undone": bool(r["undone"])} for r in rows]

    def undo(self, activity_id: str) -> dict:
        a = self.db.one("SELECT * FROM activity WHERE id = ?", (activity_id,))
        if a is None or not self.mine_or_shared(a["owner"]):
            raise BrainError("No such change.", 404)
        if a["undone"]:
            raise BrainError("That change was already undone.")
        before = json.loads(a["before"]) if a["before"] else None
        table = "entries" if a["item_type"] == "entry" else "links"
        if a["action"] in ("added", "proposed", "linked"):
            if a["item_type"] == "entry":
                self.undo_contacts_of(a["item_id"])
            self.db.delete(table, a["item_id"])
        elif a["action"] in ("changed", "accepted"):
            current_row = self.db.one(f"SELECT * FROM {table} WHERE id = ?", (a["item_id"],))  # noqa: S608
            if current_row is None:
                raise BrainError("It was removed since, so this can't be undone.")
            self.db.update(table, a["item_id"], {k: v for k, v in before.items() if k != "id"})
        elif a["action"] in ("forgot", "rejected", "forgot_all"):
            if self.db.entry(a["item_id"]):
                raise BrainError("It's already back.")
            self.db.insert("entries", before["entry"])
            self._restore_around(before)
        elif a["action"] == "merged":
            self._undo_merge(before, a["id"])
        elif a["action"] == "not_person":
            self._undo_not_person(before)
        elif a["action"] == "not_person_name":
            self.db.run(
                "DELETE FROM not_people WHERE owner = ? AND name = ?", (a["owner"], before["name"])
            )
        elif a["action"] == "tidied":
            self._reopen(before)
        elif a["action"] == "contact_added":
            self.undo_contact(a["item_id"], json.loads(a["after"] or "{}"))
        elif a["action"] == "unlinked":
            ends = all(self.db.entry(x) for x in (before["from_id"], before["to_id"]))
            if not ends:
                raise BrainError("One of its entries is gone, so this can't be undone.")
            if not self.db.link(before["id"]):
                self.db.insert("links", before)
        else:
            raise BrainError("That change can't be undone.")
        self.db.update("activity", activity_id, {"undone": 1})
        self.log(a["owner"], "undid", a["item_type"], a["item_id"], f"Undid: {a['summary']}")
        return {"undone": True}

    def settings(self, owner: str | None = None) -> dict:
        owner = self.me() if owner is None else owner
        return DEFAULTS | self.db.settings(owner)

    def save_settings(self, fields: dict) -> dict:
        current_settings = self.settings()
        for k, default in DEFAULTS.items():
            value = fields.get(k)
            if value is None:
                continue
            if isinstance(default, bool):
                current_settings[k] = bool(value)
            elif k == "map_layout" and value in MAP_LAYOUTS:
                current_settings[k] = value
        self.db.save_settings(self.me(), current_settings)
        return current_settings

    def ask(
        self,
        text: str,
        topic: str = "",
        about: str | None = None,
        why: str = "",
        weight: float = 1.0,
        owner: str | None = None,
        subject: dict | None = None,
        source: dict | None = None,
        source_text: str = "",
    ) -> dict | None:
        """Add a question for this person, if it passes the rules in ``asking`` (AMY-190).
        None when it doesn't; ``self.declined`` then says why."""
        owner = self.me() if owner is None else owner
        text = (text or "").strip()[:500]
        topic = (topic or "").strip().lower()[:60]
        self.declined = None
        if not text:
            raise BrainError("Write the question.")
        src = (
            {k: source.get(k) for k in ("app", "id", "label", "open") if source.get(k)}
            if source and source.get("app") and source.get("id")
            else None
        )
        reason = self.vet(owner, text, topic, about, subject, src, source_text)
        if reason:
            self.declined = reason
            return None
        row = {
            "id": new_id(),
            "owner": owner,
            "text": text,
            "topic": topic,
            "about": about,
            "why": asking.plain_why(why)[:300],
            "weight": max(0.0, min(float(weight), 10.0)),
            "status": "open",
            "answer": None,
            "created_at": now(),
            "closed_at": None,
            "subject": json.dumps(subject) if subject else None,
            "source": json.dumps(src) if src else None,
            "reason": None,
        }
        self.db.insert("questions", row)
        return row

    def vet(
        self,
        owner: str,
        text: str,
        topic: str = "",
        about: str | None = None,
        subject: dict | None = None,
        source: dict | None = None,
        source_text: str = "",
        skip: str | None = None,
        budget: bool = True,
    ) -> str | None:
        """Why this question shouldn't be asked (a key of ``asking.REASONS``), or None."""
        if topic and self.db.one(
            "SELECT 1 FROM muted_topics WHERE owner = ? AND topic = ?", (owner, topic)
        ):
            return "muted"
        if source and self.muted_source(owner, "source", source_key(source)):
            return "muted"
        if about:
            e = self.db.entry(about)
            if e is None or e["owner"] not in (owner, SHARED):
                return "gone"
            if self.muted_source(owner, "entry", about):
                return "muted"
            if not e.get("self_of") and e["kind"] not in asking.WORLD_KINDS:
                return "not_yours"
            if (
                e["kind"] == "person"
                and not e.get("self_of")
                and self.is_self_ref(e["title"], owner)
            ):
                return "not_yours"
            if e["kind"] == "person" and not e.get("self_of") and not e.get("human"):
                return "unconfirmed"
        elif not subject:
            return "no_about"
        if asking.general(text):
            return "general"
        if asking.momentary(text):
            return "momentary"
        if self.directory_on and asking.contact_detail(text):
            return "directory"
        if source_text and asking.answered_in(text, source_text):
            return "in_source"
        check = (subject or {}).get("check")
        for q in self.db.rows(
            "SELECT id, text, about, topic, status, subject FROM questions WHERE owner = ?",
            (owner,),
        ):
            if q["id"] == skip:
                continue
            if check:
                other = json.loads(q["subject"]) if q["subject"] else {}
                if asking.photo_check(subject):
                    if other.get("check") in asking.PHOTO_CHECKS and other.get(
                        "immich_id"
                    ) == subject.get("immich_id"):
                        return "duplicate"
                    continue
                if other.get("check") == check and fold_title(other.get("title")) == fold_title(
                    (subject or {}).get("title")
                ):
                    return "duplicate"
                continue
            if asking.similar(q["text"], text):
                return "duplicate"
            if q["status"] == "open" and about and q["about"] == about and q["topic"] == topic:
                return "duplicate"
        if budget:
            open_rows = self.db.rows(
                "SELECT source, subject FROM questions WHERE owner = ? AND status = 'open'",
                (owner,),
            )
            if len(open_rows) >= asking.MAX_OPEN:
                return "budget"
            if source and not check:
                key = source_key(source)
                same = [
                    r
                    for r in open_rows
                    if r["source"]
                    and source_key(r["source"]) == key
                    and '"check"' not in (r["subject"] or "")
                ]
                if len(same) >= asking.PER_SOURCE:
                    return "budget"
        return None

    def about_ref(self, ref: str) -> str | None:
        """The id of the entry a question names (a title, an id, or "me"), or None."""
        ref = (ref or "").strip()
        if not ref:
            return None
        if self.is_self_ref(ref):
            you = self.self_entry()
            return you["id"] if you else None
        try:
            return self.resolve(ref)["id"]
        except BrainError:
            return None

    def muted_source(self, owner: str, kind: str, ref: str) -> bool:
        return bool(
            self.db.one(
                "SELECT 1 FROM muted_sources WHERE owner = ? AND kind = ? AND ref = ?",
                (owner, kind, ref),
            )
        )

    def mute_source(self, kind: str, ref: str, label: str = "", muted: bool = True) -> list[dict]:
        me = self.me()
        if muted:
            self.db.run(
                "INSERT OR IGNORE INTO muted_sources (owner, kind, ref, label) VALUES (?, ?, ?, ?)",
                (me, kind, ref, (label or "")[:200]),
            )
        else:
            self.db.run(
                "DELETE FROM muted_sources WHERE owner = ? AND kind = ? AND ref = ?",
                (me, kind, ref),
            )
        return self.muted_sources()

    def muted_sources(self) -> list[dict]:
        return self.db.rows(
            "SELECT kind, ref, label FROM muted_sources WHERE owner = ? ORDER BY label",
            (self.me(),),
        )

    def questions(self, status: str = "open") -> list[dict]:
        rows = self.db.rows(
            "SELECT * FROM questions WHERE owner = ? AND status = ? "
            "ORDER BY weight DESC, created_at DESC LIMIT 200",
            (self.me(), status),
        )
        return [shown(q) for q in rows]

    def question(self, qid: str) -> dict:
        q = self.db.one("SELECT * FROM questions WHERE id = ? AND owner = ?", (qid, self.me()))
        if q is None:
            raise BrainError("No such question.", 404)
        return q

    def answer(self, qid: str, answer: str) -> dict:
        with recording() as ids:
            result = self._answer(qid, answer)
        self.db.update("questions", qid, {"changes": json.dumps(ids)})
        return result

    def closed_by_talk(self, qid: str, answer: str, ids: list[str]) -> None:
        """A question settled in a talk with Amy: the changes the talk made are its answer."""
        self.db.update(
            "questions",
            qid,
            {
                "status": "answered",
                "answer": answer[:5000],
                "closed_at": now(),
                "changes": json.dumps(ids),
            },
        )

    def redo(self, qid: str) -> dict:
        """Take an answer back (AMY-204): undo what it changed, where nothing has changed it
        since, and ask the question again. What can't be undone stays, and is listed. A skipped
        question can be asked again the same way."""
        q = self.question(qid)
        if q["status"] not in ("answered", "skipped"):
            raise BrainError("This question is still open.")
        kept: list[str] = []
        undone = 0
        for activity_id in reversed(json.loads(q.get("changes") or "[]")):
            a = self.db.one("SELECT summary, undone FROM activity WHERE id = ?", (activity_id,))
            if a is None or a["undone"]:
                continue
            try:
                self.undo(activity_id)
                undone += 1
            except BrainError:
                kept.append(a["summary"])
        self.db.update(
            "questions",
            qid,
            {"status": "open", "closed_at": None, "changes": None, "reason": None},
        )
        return {"reopened": True, "undone": undone, "kept": kept, "answer": q.get("answer")}

    def _answer(self, qid: str, answer: str) -> dict:
        q = self.question(qid)
        answer = (answer or "").strip()[:5000]
        if not answer:
            raise BrainError("Write an answer, or skip the question.")
        self.db.update(
            "questions", qid, {"status": "answered", "answer": answer, "closed_at": now()}
        )
        if q.get("subject"):
            return self._answer_subject(q, json.loads(q["subject"]), answer)
        about = self.db.entry(q["about"]) if q["about"] else None
        if about and self.can_edit(about):
            note = f"{q['text']}\n{answer}"
            details = (about["details"] + "\n\n" + note).strip() if about["details"] else note
            self.update(about["id"], {"details": details})
            return {"answered": True, "entry": about["id"]}
        title = (q["topic"] or q["text"]).strip().rstrip("?")[:200]
        e = self.add(title, "fact", f"{q['text']}\n{answer}", proposed=False)
        return {"answered": True, "entry": e["id"]}

    def _answer_subject(self, q: dict, subject: dict, answer: str) -> dict:
        """An answer about someone or something in your life: it goes into their entry (made
        if needed), linked to you. "Is X a real person you know?" (AMY-253): yes adds them as
        a real person with what the document said; no keeps Brain from asking again."""
        if subject.get("check") == "person":
            return self._answer_person(q, subject, answer)
        if subject.get("check") in ("photo_person", "photo_face"):
            return self._answer_photo(q, subject, answer)
        note = f"{q['text']}\n{answer}"
        kind = kind_of(subject.get("kind"))
        you = self.self_entry()
        made = []
        for title in [str(subject["title"]), *[str(x) for x in subject.get("also") or []]]:
            e = self.find_same(self.me(), title, kind)
            if e is None:
                e = self.add(title, kind, note, proposed=False)
            elif answer not in e["details"]:
                e = self.update(e["id"], {"details": tidy(f"{e['details']}\n\n{note}")})
            made.append(e["id"])
            if you and subject.get("link") and you["id"] != e["id"]:
                ends = (e["id"], you["id"]) if subject.get("to_you") else (you["id"], e["id"])
                try:
                    self.link(*ends, str(subject["link"]))
                except BrainError:
                    pass
        return {"answered": True, "entry": made[0], "entries": made}

    def _answer_person(self, q: dict, subject: dict, answer: str) -> dict:
        title = str(subject["title"])
        yes = people.said_yes(answer)
        if yes is False:
            self.db.run(
                "INSERT OR IGNORE INTO not_people (owner, name, at) VALUES (?, ?, ?)",
                (self.me(), title, now()),
            )
            self.log(self.me(), "not_person_name", "question", q["id"],
                     f"“{title}” isn't a person", before={"name": title})  # fmt: skip
            return {"answered": True, "entry": None, "not_person": True}
        extra = "" if yes else answer
        details = tidy("\n\n".join(x for x in (str(subject.get("details") or ""), extra) if x))
        e = self.find_same(self.me(), title, "person")
        if e is None:
            source = json.loads(q["source"]) if q.get("source") else None
            e = self.add(title, "person", details, source=source, proposed=False, human=True)
            if source:
                self.record_source(e["id"], source, str(subject.get("details") or ""))
        else:
            e = self.real_person(e["id"])
        return {"answered": True, "entry": e["id"]}

    def answer_who(
        self,
        qid: str,
        name: str = "",
        entry_id: str | None = None,
        note: str = "",
        not_known: bool = False,
    ) -> dict:
        """Answer "Who is this?" about someone in the person's photos (AMY-279): a name (or
        someone already in Brain), what they are to you, or that you don't know them."""
        q = self.question(qid)
        subject = json.loads(q["subject"]) if q.get("subject") else {}
        if subject.get("check") not in ("photo_person", "photo_face"):
            raise BrainError("This question isn't about someone in your photos.")
        if q["status"] != "open":
            raise BrainError("This question is already answered.")
        with recording() as ids:
            result = self._answer_photo(
                q, subject, (note or "").strip()[:5000], name=name, entry_id=entry_id,
                not_known=not_known,
            )  # fmt: skip
        self.db.update("questions", qid, {"changes": json.dumps(ids)})
        return result

    def _answer_photo(
        self,
        q: dict,
        subject: dict,
        answer: str,
        name: str = "",
        entry_id: str | None = None,
        not_known: bool = False,
    ) -> dict:
        """Someone in your photos: they become (or are linked to) a real person in your brain,
        and their Directory contact is linked to their Immich face once it exists."""
        said = people.said_yes(answer) if answer else None
        if not_known or (said is False and not name and not entry_id):
            self.db.update(
                "questions", q["id"],
                {"status": "answered", "answer": answer or "Not someone I know",
                 "closed_at": now(), "reason": "not_known"},
            )  # fmt: skip
            return {"answered": True, "entry": None, "not_known": True}
        e = None
        if entry_id:
            e = self.entry(entry_id, edit=True)
            if e["kind"] != "person":
                raise BrainError("Pick a person.")
        title = " ".join((name or "").split())[:200] or str(subject.get("title") or "")
        note = "" if said is not None or fold_title(answer) == fold_title(title) else answer
        if e is None and not title:
            guess = " ".join(re.split(r"[,.;:!?\n]", answer or "", maxsplit=1)[0].split())
            if not guess or len(guess.split()) > 5 or said is not None:
                raise BrainError("Give their name, or pick someone you already told Brain about.")
            title, note = guess[:200], answer if fold_title(answer) != fold_title(guess) else ""
        seen = photo_line(subject)
        details = tidy("\n\n".join(x for x in (seen, note) if x))
        if e is None:
            e = self.find_same(self.me(), title, "person")
        if e is None:
            e = self.add(title, "person", details, proposed=False, human=True)
        else:
            if not e.get("human"):
                self.real_person(e["id"])
            e = self.db.entry(e["id"])
            extra = [x for x in (seen, note) if x and x not in (e["details"] or "")]
            if extra:
                self.update(e["id"], {"details": tidy("\n\n".join([e["details"] or "", *extra]))})
        self.db.update(
            "questions", q["id"],
            {"status": "answered", "answer": answer or e["title"], "closed_at": now()},
        )  # fmt: skip
        self.db.run(
            "INSERT INTO photo_people (owner, immich_id, entry_id, linked, at) VALUES "
            "(?, ?, ?, 0, ?) ON CONFLICT(owner, immich_id) DO UPDATE SET "
            "entry_id = excluded.entry_id, linked = 0, at = excluded.at",
            (self.me(), str(subject["immich_id"]), e["id"], now()),
        )
        return {"answered": True, "entry": e["id"]}

    def gaps(self, owner: str) -> list[dict]:
        """Questions for obvious gaps, found without AI: someone or a pet named in a fact
        about you with no entry of their own, and people with no links at all."""
        rows = self.db.rows("SELECT * FROM entries WHERE owner = ? AND status = 'active'", (owner,))
        titles = {r["title"].lower() for r in rows} | {self.self_name(owner).lower()}
        out: list[dict] = []
        for e in rows:
            if e["kind"] not in ABOUT_YOU:
                continue
            text = f"{e['title']}. {e['details']}"
            found = [(m.group(2), m.group(1).lower(), False) for m in FAMILY.finditer(text)]
            pets = [
                (name, m.group(1).lower(), True)
                for m in PETS.finditer(text)
                for name in NAME.findall(m.group(2))
            ]
            groups: dict[tuple[str, bool], list[str]] = {}
            for name, rel, pet in found + pets:
                if name in NOT_NAMES or name.lower() in titles:
                    continue
                titles.add(name.lower())
                groups.setdefault((rel, pet), []).append(name)
            for (rel, pet), names in groups.items():
                link = "owns" if pet else {"friend": "friend_of", "boss": "manages",
                                           "manager": "manages"}.get(rel, "family_of")  # fmt: skip
                out.append({
                    "text": asking.about_them(names, rel),
                    "topic": "pets" if pet else "family" if link == "family_of" else "people",
                    "why": f"{asking.listed(names)} {'come' if len(names) > 1 else 'comes'} up "
                           f"in “{e['title']}” but {'have' if len(names) > 1 else 'has'} no "
                           "entry yet.",
                    "about": None,
                    "subject": {"title": names[0], "also": names[1:],
                                "kind": "thing" if pet else "person",
                                "link": link, "to_you": link == "manages"},
                })  # fmt: skip
        linked = {
            i
            for r in self.db.rows("SELECT from_id, to_id FROM links WHERE owner = ?", (owner,))
            for i in (r["from_id"], r["to_id"])
        }
        settled = now() - asking.SETTLE_DAYS * 86400
        for e in rows:
            if (
                e["kind"] == "person"
                and e.get("human")
                and not e.get("self_of")
                and e["id"] not in linked
                and (e.get("created_at") or 0) < settled
                and not self.is_self_ref(e["title"], owner)
            ):
                out.append({
                    "text": f"How do you know {e['title']}?",
                    "topic": "people",
                    "why": f"{e['title']} isn't connected to anything yet.",
                    "about": e["id"],
                    "subject": {"title": e["title"], "kind": "person", "link": "knows"},
                })  # fmt: skip
        return out

    def ask_gaps(self, per_brain: int = 3) -> int:
        """Ask a few gap questions in every brain that learns on its own. Muted topics and
        questions already asked (answered or skipped) are left out."""
        self.expire_questions()
        owners = {r["owner"] for r in self.db.rows("SELECT DISTINCT owner FROM entries")}
        asked = 0
        for owner in owners - {SHARED}:
            if not self.settings(owner).get("auto_analyze", True):
                continue
            self.self_entry(owner)
            n = 0
            for g in self.gaps(owner):
                if n >= per_brain:
                    break
                q = self.ask(g["text"], g["topic"], g["about"], g["why"], owner=owner,
                             subject=g["subject"])  # fmt: skip
                n += q is not None
            asked += n
        return asked

    def skip(self, qid: str, mute: bool = False, not_for_me: bool = False) -> dict:
        """Skip a question. ``mute`` stops questions on its topic; ``not_for_me`` also stops
        questions about the same entry and from the same file or chat."""
        q = self.question(qid)
        self.db.update(
            "questions",
            qid,
            {
                "status": "skipped",
                "closed_at": now(),
                "reason": "not_for_me" if not_for_me else None,
            },
        )
        if (mute or (not_for_me and not q["about"] and not q.get("source"))) and q["topic"]:
            self.db.run(
                "INSERT OR IGNORE INTO muted_topics (owner, topic) VALUES (?, ?)",
                (self.me(), q["topic"]),
            )
            mute = True
        if not_for_me:
            if q["about"]:
                e = self.db.entry(q["about"])
                self.mute_source("entry", q["about"], e["title"] if e else "")
            src = json.loads(q["source"]) if q.get("source") else None
            if src:
                self.mute_source("source", source_key(src), src.get("label") or src["app"])
        return {"skipped": True, "muted": bool(mute and q["topic"])}

    def skip_source(self, qid: str) -> dict:
        """Skip every open question from the same file or chat as this one, and ask nothing
        more from it."""
        q = self.question(qid)
        if not q.get("source"):
            raise BrainError("This question didn't come from a file or a chat.")
        src = json.loads(q["source"])
        key = source_key(src)
        n = 0
        for r in self.db.rows(
            "SELECT id, source FROM questions WHERE owner = ? AND status = 'open'", (self.me(),)
        ):
            if r["source"] and source_key(r["source"]) == key:
                self.db.update(
                    "questions", r["id"], {"status": "skipped", "closed_at": now(),
                                           "reason": "not_for_me"}
                )  # fmt: skip
                n += 1
        self.mute_source("source", key, src.get("label") or src["app"])
        return {"skipped": n}

    def expire_questions(self, days: int = asking.EXPIRE_DAYS) -> int:
        """Open questions nobody answered for ``days`` are skipped."""
        return self.db.run(
            "UPDATE questions SET status = 'skipped', closed_at = ?, reason = 'expired' "
            "WHERE status = 'open' AND created_at < ?",
            (now(), now() - days * 86400),
        )

    def recheck_questions(self) -> int:
        """Skip open questions that fail the rules (AMY-190), and keep each brain within its
        budget, best first. One Activity line per brain; Undo reopens them."""
        retired = 0
        owners = {r["owner"] for r in self.db.rows("SELECT DISTINCT owner FROM questions")}
        for owner in owners:
            regrouped = self._regroup(owner)
            rows = self.db.rows(
                "SELECT * FROM questions WHERE owner = ? AND status = 'open' "
                "ORDER BY weight DESC, created_at ASC",
                (owner,),
            )
            keep: list[dict] = []
            gone: list[str] = []
            for q in rows:
                subject = json.loads(q["subject"]) if q.get("subject") else None
                src = json.loads(q["source"]) if q.get("source") else None
                reason = self.vet(
                    owner, q["text"], q["topic"], q["about"], subject, src, skip=q["id"],
                    budget=False,
                )  # fmt: skip
                if (
                    reason is None
                    and not asking.photo_check(subject)
                    and any(asking.similar(k["text"], q["text"]) for k in keep)
                ):
                    reason = "duplicate"
                if reason is None and len(keep) >= asking.MAX_OPEN:
                    reason = "budget"
                if reason is None:
                    keep.append(q)
                    continue
                self.db.update(
                    "questions", q["id"], {"status": "skipped", "closed_at": now(),
                                           "reason": "recheck"}
                )  # fmt: skip
                gone.append(q["id"])
            gone += regrouped["skipped"]
            if gone:
                self.log(
                    owner,
                    "tidied",
                    "questions",
                    owner,
                    f"{len(gone)} question{'s' if len(gone) != 1 else ''} that weren't yours "
                    "to answer (skipped)",
                    before={"questions": gone, "texts": regrouped["texts"]},
                )
                retired += len(gone)
        return retired

    def _regroup(self, owner: str) -> dict:
        """Older gap questions asked one name at a time ("Tell me about Scry, your cat?"):
        one question for all the names found in the same fact, in plainer words."""
        skipped: list[str] = []
        texts: dict[str, dict] = {}
        groups: dict[tuple[str, str], list[dict]] = {}
        for q in self.db.rows(
            "SELECT * FROM questions WHERE owner = ? AND status = 'open' AND about IS NULL "
            "ORDER BY created_at ASC",
            (owner,),
        ):
            m = OLD_GAP.match(q["text"] or "")
            fact = asking.FACT_IN_WHY.search(q["why"] or "")
            if not (m and fact and q.get("subject")):
                continue
            groups.setdefault((fact.group(1), m.group(2)), []).append(q | {"name": m.group(1)})
        for (fact, rel), qs in groups.items():
            names = [q["name"] for q in qs]
            first = qs[0]
            subject = json.loads(first["subject"]) | {"title": names[0], "also": names[1:]}
            texts[first["id"]] = {"text": first["text"], "why": first["why"],
                                  "subject": first["subject"]}  # fmt: skip
            self.db.update("questions", first["id"], {
                "text": asking.about_them(names, rel),
                "why": f"{asking.listed(names)} {'come' if len(names) > 1 else 'comes'} up in "
                       f"“{fact}” but {'have' if len(names) > 1 else 'has'} no entry yet.",
                "subject": json.dumps(subject),
            })  # fmt: skip
            for q in qs[1:]:
                self.db.update("questions", q["id"], {"status": "skipped", "closed_at": now(),
                                                      "reason": "recheck"})  # fmt: skip
                skipped.append(q["id"])
        return {"skipped": skipped, "texts": texts}

    def _reopen(self, before: dict) -> None:
        for qid, old in (before.get("texts") or {}).items():
            self.db.update("questions", qid, old)
        for qid in before.get("questions", []):
            self.db.run(
                "UPDATE questions SET status = 'open', closed_at = NULL, reason = NULL "
                "WHERE id = ? AND status = 'skipped' AND reason = 'recheck'",
                (qid,),
            )

    def muted(self) -> list[str]:
        rows = self.db.rows(
            "SELECT topic FROM muted_topics WHERE owner = ? ORDER BY topic", (self.me(),)
        )
        return [r["topic"] for r in rows]

    def set_muted(self, topic: str, muted: bool) -> list[str]:
        topic = (topic or "").strip().lower()[:60]
        if not topic:
            raise BrainError("Name the topic.")
        if muted:
            self.db.run(
                "INSERT OR IGNORE INTO muted_topics (owner, topic) VALUES (?, ?)",
                (self.me(), topic),
            )
            self.db.run(
                "UPDATE questions SET status = 'skipped', closed_at = ? WHERE owner = ? AND "
                "status = 'open' AND topic = ?",
                (now(), self.me(), topic),
            )
        else:
            self.db.run(
                "DELETE FROM muted_topics WHERE owner = ? AND topic = ?", (self.me(), topic)
            )
        return self.muted()

    def counts(self) -> dict:
        return {
            "proposed": len(self.visible(status="proposed", limit=1000)),
            "questions": len(self.questions()),
        }


def source_key(source: dict | str) -> str:
    """A file or chat a question came from, as one string ("docs:abc123")."""
    if isinstance(source, str):
        source = json.loads(source)
    return f"{source.get('app')}:{source.get('id')}"


def shown(q: dict) -> dict:
    """A question as the API shows it: where it came from, and why Brain skipped it. A
    question about someone or an album in the person's photos says which (AMY-279)."""
    out = {k: v for k, v in q.items() if k not in ("source", "subject")}
    out["source"] = json.loads(q["source"]) if q.get("source") else None
    out["reason_text"] = asking.REASONS.get(q.get("reason") or "")
    out["from"] = asking.where_from(q, out["source"])
    subject = json.loads(q["subject"]) if q.get("subject") else None
    if asking.photo_check(subject):
        out["photo"] = {
            "kind": {"photo_person": "person", "photo_face": "face"}.get(subject["check"], "album"),
            "name": subject.get("title") or "",
            "photos": subject.get("photos") or 0,
            "albums": [str(a) for a in subject.get("albums") or []][:5],
            "face": subject["check"] != "photo_album",
        }
    return out


def photo_line(subject: dict) -> str:
    """ "In 240 of your photos (Lisbon 2024, Christmas 2025)." """
    n = int(subject.get("photos") or 0)
    if not n:
        return ""
    albums = [str(a) for a in subject.get("albums") or []][:3]
    where = f" ({', '.join(albums)})" if albums else ""
    return f"In {n} of your photos{where}."
