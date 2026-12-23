"""Talking it through with Amy (AMY-203, AMY-204, AMY-205).

A question Brain asked, or an entry someone thinks is wrong, opens a short conversation instead
of a single box. Amy reads what the person says and either asks one follow-up (when the answer
is unclear, partial, or a question back), lets it go (when they don't know), or proposes the
changes she would make, in plain words. Nothing changes until the person says Save; the changes
then go through the same checks as anything Amy learns (``Brain.learn``) and each one is in
Activity with Undo. An answered question can be answered again: what the old answer changed is
undone where nothing has changed it since, and the talk starts over with the old answer shown.

Without the AI Platform a question still takes a plain answer, saved as written, and an entry
can still be edited by hand.
"""

import json
import logging
import re

from amy_common.ai import AIClient, AIError

from app.brain import Brain, BrainError, recording
from app.db import new_id, now

log = logging.getLogger(__name__)

MAX_TURNS = 12
SOURCE = {"app": None, "label": "Talk with Amy"}
DONT_KNOW = re.compile(
    r"^\s*(?:i\s+(?:do\s*n[o']?t|dont)\s+know|no\s+idea|not\s+sure|dunno|idk|pass|"
    r"i\s+(?:do\s*n[o']?t|dont)\s+remember|rather\s+not\s+say|skip(?:\s+it)?)\b[\s.!]*$",
    re.I,
)
PROMPT = """You are Amy. You help someone keep their Brain right: what you know about their
life and work (people, projects, places, facts, preferences and how they relate). You are
talking with them about {what}.

Answer with JSON only:
{{"reply": "what you say back: short, warm, plain words",
 "ask": false,
 "done": false,
 "changes": {{
  "update": [{{"id": "<entry id>", "title": "only if it changes",
              "kind": "only if it changes", "details": "the entry's full new details"}}],
  "add": [{{"title": "...", "kind": "person|project|organization|place|event|decision|fact|
            preference|howto|topic|thing", "details": "..."}}],
  "links": [{{"from": "<entry title or me>", "to": "<entry title or me>",
             "type": "family_of|married_to|friend_of|knows|works_on|works_at|manages|
             member_of|leads|part_of|lives_in|located_in|owns|uses|related"}}],
  "forget": ["<entry id>"]}}}}

Rules:
- If what they said is unclear, partial, or a question back ("what do you want to know?"),
  set "ask": true and ask ONE short, concrete follow-up in "reply"; leave "changes" empty.
- If they don't know, don't want to say, or say it doesn't apply, reply kindly, set
  "done": true and leave "changes" empty.
- Otherwise propose the smallest changes that record exactly what they told you: nothing they
  didn't say, no guesses. In "reply", say in one or two sentences what you'll remember.
- To correct an entry, give its full new details with the wrong part gone, and a new title or
  kind only if those are wrong. Forget an entry only if they say it is wholly wrong.
- Use "me" for the person themselves in links. Only use entry ids listed below.
- Never keep passwords, secrets, or anything about health, religion, politics or sexuality.
- Contact details (emails, phone numbers, addresses, birthdays) belong in the details of the
  person's entry; Brain moves them to Directory itself."""


def parse(text: str) -> dict:
    text = re.sub(r"```(?:json)?", "", text or "")
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise AIError("The model didn't answer with JSON.")
    try:
        data = json.loads(text[start : end + 1])
    except ValueError as exc:
        raise AIError("The model didn't answer with valid JSON.") from exc
    if not isinstance(data, dict):
        raise AIError("The model didn't answer with a JSON object.")
    return data


def their_words(messages: list[dict]) -> str:
    """What the person said in this talk: not an earlier answer shown for reference, nor what
    Amy had to ask back about."""
    words = [m for m in messages if m["role"] == "you" and not m.get("earlier")]
    kept = [m["text"] for m in words if not m.get("asked_back")]
    return "\n".join(kept or [m["text"] for m in words])


def shown(t: dict) -> dict:
    return {
        "id": t["id"],
        "kind": t["kind"],
        "ref": t["ref"],
        "status": t["status"],
        "messages": json.loads(t["messages"] or "[]"),
        "proposal": json.loads(t["proposal"]) if t.get("proposal") else None,
        "updated_at": t["updated_at"],
    }


def said(changes: dict, titles: dict[str, str]) -> list[str]:
    """The proposed changes as lines a person can read before saying Save."""
    out = []
    for u in changes.get("update") or []:
        name = titles.get(str(u.get("id")), "an entry")
        parts = []
        if u.get("title"):
            parts.append(f"rename it “{u['title']}”")
        if u.get("kind"):
            parts.append(f"make it a {u['kind']}")
        if u.get("details"):
            parts.append(f"details: {u['details']}")
        out.append(f"Change {name}: " + "; ".join(parts))
    for a in changes.get("add") or []:
        extra = f": {a['details']}" if a.get("details") else ""
        out.append(f"Add {a.get('kind') or 'thing'} “{a.get('title')}”{extra}")
    for lk in changes.get("links") or []:
        kind = str(lk.get("type") or "related").replace("_", " ")
        ends = [
            "you" if str(x).lower() in ("me", "you") else x for x in (lk.get("from"), lk.get("to"))
        ]
        out.append(f"Link {ends[0]} {kind} {ends[1]}")
    for f in changes.get("forget") or []:
        out.append(f"Forget {titles.get(str(f), 'an entry')}")
    if changes.get("answer"):
        out.append(f"Save your answer as written: {changes['answer']}")
    return [line[:400] for line in out]


class Talks:
    def __init__(self, brain: Brain, ai: AIClient | None, pick_model):
        self.brain = brain
        self.ai = ai
        self.pick_model = pick_model

    def mine(self, kind: str, ref: str) -> dict | None:
        return self.brain.db.one(
            "SELECT * FROM talks WHERE owner = ? AND kind = ? AND ref = ? AND status = 'open' "
            "ORDER BY updated_at DESC LIMIT 1",
            (self.brain.me(), kind, ref),
        )

    def get(self, talk_id: str) -> dict:
        t = self.brain.db.one(
            "SELECT * FROM talks WHERE id = ? AND owner = ?", (talk_id, self.brain.me())
        )
        if t is None:
            raise BrainError("No such talk.", 404)
        return t

    def current(self, kind: str, ref: str) -> dict | None:
        self.subject(kind, ref)
        t = self.mine(kind, ref)
        return shown(t) if t else None

    def subject(self, kind: str, ref: str) -> dict:
        """The question or entry being talked about, checked to be the person's."""
        if kind == "question":
            return self.brain.question(ref)
        if kind == "entry":
            return self.brain.entry(ref, edit=True)
        raise BrainError("Talk about a question or an entry.")

    def start(self, kind: str, ref: str, messages: list[dict] | None = None) -> dict:
        t = {
            "id": new_id(),
            "owner": self.brain.me(),
            "kind": kind,
            "ref": ref,
            "messages": json.dumps(messages or []),
            "proposal": None,
            "status": "open",
            "created_at": now(),
            "updated_at": now(),
        }
        self.brain.db.insert("talks", t)
        return t

    def save(self, t: dict, messages: list[dict], proposal: dict | None, status: str) -> dict:
        fields = {
            "messages": json.dumps(messages[-2 * MAX_TURNS :]),
            "proposal": json.dumps(proposal) if proposal else None,
            "status": status,
            "updated_at": now(),
        }
        self.brain.db.update("talks", t["id"], fields)
        return shown(t | fields)

    async def say(self, kind: str, ref: str, text: str) -> dict:
        text = (text or "").strip()[:4000]
        if not text:
            raise BrainError("Say something first.")
        subject = self.subject(kind, ref)
        if kind == "question" and subject["status"] != "open":
            raise BrainError("This question is already answered. Answer it again first.")
        t = self.mine(kind, ref) or self.start(kind, ref)
        messages = json.loads(t["messages"] or "[]") + [{"role": "you", "text": text, "at": now()}]
        if DONT_KNOW.match(text):
            return self.let_go(t, kind, subject, messages)
        if sum(m["role"] == "you" for m in messages) > MAX_TURNS:
            raise BrainError("That's a long talk. Save what Amy has, or start again.")
        try:
            data = await self.think(kind, subject, messages)
        except (AIError, BrainError) as exc:
            log.info("Talk without Amy: %s", exc)
            return self.without_ai(t, kind, messages)
        reply = str(data.get("reply") or "").strip()[:1500]
        changes = self.allowed(data.get("changes") or {}, kind, subject)
        if data.get("done") and not any(changes.values()):
            return self.let_go(t, kind, subject, messages, reply or None)
        if data.get("ask") or not any(changes.values()):
            reply = reply or "Could you tell me a bit more?"
            messages[-1]["asked_back"] = True
            messages.append({"role": "amy", "text": reply, "at": now()})
            return self.save(t, messages, None, "open")
        titles = self.titles(changes)
        proposal = {"changes": changes, "lines": said(changes, titles)}
        messages.append({"role": "amy", "text": reply or "Here's what I'd save.", "at": now()})
        return self.save(t, messages, proposal, "open")

    def let_go(
        self, t: dict, kind: str, subject: dict, messages: list[dict], reply: str | None = None
    ) -> dict:
        if kind == "question":
            self.brain.skip(subject["id"])
            self.brain.db.update("questions", subject["id"], {"reason": "dont_know"})
            reply = reply or "No problem, I've set that question aside."
        else:
            reply = reply or "Okay, I'll leave it as it is."
        messages.append({"role": "amy", "text": reply, "at": now()})
        return self.save(t, messages, None, "done")

    def without_ai(self, t: dict, kind: str, messages: list[dict]) -> dict:
        if kind == "question":
            changes = {"answer": their_words(messages)}
            reply = "Amy isn't available right now, so I'll save your answer as you wrote it."
            proposal = {"changes": changes, "lines": said(changes, {})}
            messages.append({"role": "amy", "text": reply, "at": now()})
            return self.save(t, messages, proposal, "open")
        reply = "Amy isn't available right now. You can still change the entry directly."
        messages.append({"role": "amy", "text": reply, "at": now()})
        return self.save(t, messages, None, "open")

    def context(self, kind: str, subject: dict, messages: list[dict]) -> tuple[str, str]:
        """What Amy is told: the question or entry, the entries it touches, the talk so far."""
        b = self.brain
        you = b.self_entry()
        lines = [f"The person is {you['title']} (entry id {you['id']})." if you else ""]
        ids: list[str] = []
        if kind == "question":
            what = "a question Brain asked them"
            lines.append(f"Brain asked: {subject['text']}")
            if subject.get("why"):
                lines.append(f"Why it asked: {subject['why']}")
            if subject.get("about"):
                ids.append(subject["about"])
            if subject.get("subject"):
                sub = json.loads(subject["subject"])
                same = b.find_same(b.me(), str(sub.get("title") or ""), str(sub.get("kind") or ""))
                if same:
                    ids.append(same["id"])
                else:
                    lines.append(f"It is about {sub.get('title')}, who has no entry yet.")
        else:
            what = "an entry they think is wrong or incomplete"
            ids.append(subject["id"])
        words = " ".join(m["text"] for m in messages if m["role"] == "you")
        ids += [e["id"] for e in b.search(words[:300], limit=8)]
        seen: set[str] = set()
        for entry_id in ids:
            if entry_id in seen:
                continue
            seen.add(entry_id)
            e = b.db.entry(entry_id)
            if e is None or not b.can_see(e):
                continue
            lines.append(
                f"Entry {e['id']}: {e['title']} ({e['kind']})"
                + (f"\n  details: {e['details'][:1500]}" if e["details"] else "")
            )
            for lk in b.links_of({e["id"]})[:10]:
                a, c = b.db.entry(lk["from_id"]), b.db.entry(lk["to_id"])
                if a and c:
                    lines.append(f"  link: {a['title']} {lk['type']} {c['title']}")
        talk = "\n".join(
            f"{'Them' if m['role'] == 'you' else 'Amy'}: {m['text']}" for m in messages
        )
        return what, "\n".join(x for x in lines if x) + f"\n\nThe talk so far:\n{talk}"

    async def think(self, kind: str, subject: dict, messages: list[dict]) -> dict:
        if self.ai is None:
            raise AIError("Brain isn't connected to the AI Platform.")
        what, ctx = self.context(kind, subject, messages)
        model = await self.pick_model()
        reply = await self.ai.complete(
            model,
            [
                {"role": "system", "content": PROMPT.format(what=what)},
                {"role": "user", "content": ctx},
            ],
            max_tokens=1200,
            temperature=0.2,
        )
        return parse(reply)

    def allowed(self, changes: dict, kind: str, subject: dict) -> dict:
        """Only changes to entries the person may change, in the shapes ``learn`` takes."""
        b = self.brain

        def editable(entry_id: str) -> bool:
            e = b.db.entry(entry_id)
            return bool(e) and b.can_see(e) and b.can_edit(e)

        def items(key: str) -> list:
            v = changes.get(key) if isinstance(changes, dict) else None
            return [x for x in v if isinstance(x, (dict, str))][:10] if isinstance(v, list) else []

        out = {
            "update": [
                u
                for u in items("update")
                if isinstance(u, dict) and editable(str(u.get("id") or ""))
            ],
            "add": [a for a in items("add") if isinstance(a, dict) and a.get("title")],
            "links": [
                lk
                for lk in items("links")
                if isinstance(lk, dict) and lk.get("from") and lk.get("to")
            ],
            "forget": [str(f) for f in items("forget") if isinstance(f, str) and editable(f)],
        }
        return out

    def titles(self, changes: dict) -> dict[str, str]:
        out = {}
        for entry_id in [str(u.get("id")) for u in changes.get("update") or []] + list(
            changes.get("forget") or []
        ):
            e = self.brain.db.entry(entry_id)
            if e:
                out[entry_id] = f"“{e['title']}”"
        return out

    def apply(self, talk_id: str) -> dict:
        """Save what Amy proposed. Each change is in Activity with Undo."""
        t = self.get(talk_id)
        if t["status"] != "open" or not t.get("proposal"):
            raise BrainError("There's nothing to save in this talk.")
        changes = json.loads(t["proposal"])["changes"]
        messages = json.loads(t["messages"] or "[]")
        answer = their_words(messages)
        if t["kind"] == "question" and changes.get("answer"):
            result = self.brain.answer(t["ref"], str(changes["answer"]))
            done = [{"action": "answered", "text": answer[:300], "id": result.get("entry")}]
        else:
            with recording() as ids:
                done = self.brain.learn(changes, SOURCE)
            if t["kind"] == "question":
                self.brain.closed_by_talk(t["ref"], answer, ids)
        messages.append({"role": "amy", "text": "Saved.", "at": now()})
        out = self.save(t, messages, None, "done")
        return out | {"changes": done}

    def drop(self, talk_id: str) -> dict:
        """Stop the talk without saving anything."""
        t = self.get(talk_id)
        return self.save(t, json.loads(t["messages"] or "[]"), None, "dropped")

    def again(self, qid: str) -> dict:
        """Answer a question again (AMY-204): undo what the old answer changed, reopen it, and
        start a talk that shows the old answer."""
        result = self.brain.redo(qid)
        old = result.get("answer") or ""
        if old:
            note = "I've taken back your earlier answer"
            if result["kept"]:
                note += ", except what changed since: " + "; ".join(result["kept"][:5])
            note += ". What should I remember instead?"
        else:
            note = "Let's try this one again."
        messages = []
        if old:
            messages.append({"role": "you", "text": old, "at": now(), "earlier": True})
        messages.append({"role": "amy", "text": note, "at": now()})
        for old_talk in self.brain.db.rows(
            "SELECT id FROM talks WHERE owner = ? AND kind = 'question' AND ref = ? "
            "AND status = 'open'",
            (self.brain.me(), qid),
        ):
            self.brain.db.update("talks", old_talk["id"], {"status": "dropped"})
        t = self.start("question", qid, messages)
        return shown(t) | {"undone": result["undone"], "kept": result["kept"]}
