"""What Amy knows, and who may see it (AMY-124).

- Each person has their own brain. The install's owner is stored as ``@owner`` (so their brain
  survives before and after accounts); everyone else by account name.
- Shared knowledge has owner ''. Admins add and edit it.
- Everything starts **private**. Private personal entries: only their owner (and Amy working
  for them). Private shared knowledge: Amy uses it when answering, but people can't browse it,
  except admins. **Public** entries can be seen by everyone signed in.
- Proposed entries (Ask before adding is on) are only shown to their owner until accepted.
- Every change is in the activity list, and can be undone.
"""

import json
from contextlib import contextmanager
from contextvars import ContextVar

from amy_common.identity import Actor, current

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
)
VISIBILITY = ("private", "public")
DEFAULTS = {"auto_analyze": True, "ask_first": False}

_for_amy: ContextVar[bool] = ContextVar("brain_for_amy", default=False)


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


class Brain:
    def __init__(self, db: Database, owner_name=lambda: None):
        self.db = db
        self.owner_name = owner_name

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

    def shown(self, e: dict) -> dict:
        return e | {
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
    ) -> list[dict]:
        if q.strip():
            ids = self.db.search_ids(q, limit=2000)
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
        self, q: str = "", kind: str | None = None, scope: str = "all", limit: int = 1500
    ) -> dict:
        entries = self.visible(q, kind, scope, limit)
        ids = {e["id"] for e in entries}
        cache = {i: True for i in ids}
        links = [
            self.shown_link(lk)
            for lk in self.db.rows("SELECT * FROM links WHERE status = 'active'")
            if lk["from_id"] in ids and lk["to_id"] in ids and self.link_visible(lk, cache)
        ]
        return {"entries": entries, "links": links, "types": self.db.link_types()}

    def shown_link(self, link: dict) -> dict:
        return link | {
            "can_edit": self.can_edit(link),
            "owner_name": self.owner_label(link["owner"]),
        }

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
        return self.shown(e) | {"links": links}

    def log(
        self,
        owner: str,
        action: str,
        item_type: str,
        item_id: str,
        summary: str,
        before: dict | None = None,
        after: dict | None = None,
    ) -> None:
        self.db.insert(
            "activity",
            {
                "id": new_id(),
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
        }
        self.db.insert("entries", row)
        verb = "proposed" if proposed else "added"
        self.log(
            owner, verb, "entry", row["id"], f"{verb.capitalize()} {kind} “{title}”", after=row
        )
        return self.shown(row)

    def update(self, entry_id: str, fields: dict) -> dict:
        e = self.entry(entry_id, edit=True)
        changes = {}
        if "title" in fields and fields["title"] is not None:
            title = str(fields["title"]).strip()[:200]
            if not title:
                raise BrainError("Give the entry a title.")
            changes["title"] = title
        if fields.get("kind") is not None:
            changes["kind"] = kind_of(fields["kind"])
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
        self.db.delete("entries", entry_id)
        verb = "rejected" if e["status"] == "proposed" else "forgot"
        self.log(
            e["owner"],
            verb,
            "entry",
            entry_id,
            f"{verb.capitalize()} “{e['title']}”",
            before={"entry": e, "links": links},
        )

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
            self.db.delete(table, a["item_id"])
        elif a["action"] in ("changed", "accepted"):
            current_row = self.db.one(f"SELECT * FROM {table} WHERE id = ?", (a["item_id"],))  # noqa: S608
            if current_row is None:
                raise BrainError("It was removed since, so this can't be undone.")
            self.db.update(table, a["item_id"], {k: v for k, v in before.items() if k != "id"})
        elif a["action"] in ("forgot", "rejected"):
            if self.db.entry(a["item_id"]):
                raise BrainError("It's already back.")
            self.db.insert("entries", before["entry"])
            for lk in before["links"]:
                ends = all(self.db.entry(x) for x in (lk["from_id"], lk["to_id"]))
                if ends and not self.db.link(lk["id"]):
                    self.db.insert("links", lk)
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
        for k in DEFAULTS:
            if fields.get(k) is not None:
                current_settings[k] = bool(fields[k])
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
    ) -> dict | None:
        """Add a question for this person (None if the topic is muted or it was asked)."""
        owner = self.me() if owner is None else owner
        text = (text or "").strip()[:500]
        topic = (topic or "").strip().lower()[:60]
        if not text:
            raise BrainError("Write the question.")
        if topic and self.db.one(
            "SELECT 1 FROM muted_topics WHERE owner = ? AND topic = ?", (owner, topic)
        ):
            return None
        if self.db.one(
            "SELECT 1 FROM questions WHERE owner = ? AND lower(text) = lower(?)", (owner, text)
        ):
            return None
        row = {
            "id": new_id(),
            "owner": owner,
            "text": text,
            "topic": topic,
            "about": about,
            "why": (why or "").strip()[:300],
            "weight": max(0.0, min(float(weight), 10.0)),
            "status": "open",
            "answer": None,
            "created_at": now(),
            "closed_at": None,
        }
        self.db.insert("questions", row)
        return row

    def questions(self, status: str = "open") -> list[dict]:
        return self.db.rows(
            "SELECT * FROM questions WHERE owner = ? AND status = ? "
            "ORDER BY weight DESC, created_at DESC LIMIT 200",
            (self.me(), status),
        )

    def question(self, qid: str) -> dict:
        q = self.db.one("SELECT * FROM questions WHERE id = ? AND owner = ?", (qid, self.me()))
        if q is None:
            raise BrainError("No such question.", 404)
        return q

    def answer(self, qid: str, answer: str) -> dict:
        q = self.question(qid)
        answer = (answer or "").strip()[:5000]
        if not answer:
            raise BrainError("Write an answer, or skip the question.")
        self.db.update(
            "questions", qid, {"status": "answered", "answer": answer, "closed_at": now()}
        )
        about = self.db.entry(q["about"]) if q["about"] else None
        if about and self.can_edit(about):
            note = f"{q['text']}\n{answer}"
            details = (about["details"] + "\n\n" + note).strip() if about["details"] else note
            self.update(about["id"], {"details": details})
            return {"answered": True, "entry": about["id"]}
        title = (q["topic"] or q["text"]).strip().rstrip("?")[:200]
        e = self.add(title, "fact", f"{q['text']}\n{answer}", proposed=False)
        return {"answered": True, "entry": e["id"]}

    def skip(self, qid: str, mute: bool = False) -> dict:
        q = self.question(qid)
        self.db.update("questions", qid, {"status": "skipped", "closed_at": now()})
        if mute and q["topic"]:
            self.db.run(
                "INSERT OR IGNORE INTO muted_topics (owner, topic) VALUES (?, ?)",
                (self.me(), q["topic"]),
            )
        return {"skipped": True, "muted": bool(mute and q["topic"])}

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
