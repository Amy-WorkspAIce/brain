"""Brain's web API (``/api``) and the MCP endpoint (``/mcp``)."""

import json
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app import __version__
from app.brain import SHARED, Brain, BrainError, as_amy
from app.security import require_api_key

public = APIRouter()
router = APIRouter(prefix="/api", dependencies=[Depends(require_api_key)])
mcp = APIRouter(dependencies=[Depends(require_api_key)])

Visibility = Literal["private", "public"]


def _brain(request: Request) -> Brain:
    return request.app.state.brain


def _run(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except BrainError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


async def _near(request: Request, q: str) -> list[str]:
    """Entries close in meaning to ``q`` (empty without an embedding model)."""
    return await request.app.state.meaning.nearest(q) if q.strip() else []


def _admin(request: Request) -> None:
    if not _brain(request).admin():
        raise HTTPException(403, "Only admins can do that.")


@public.get("/health")
async def health() -> dict:
    return {"status": "ok", "version": __version__}


@router.get("/system")
async def system(request: Request) -> dict:
    b = _brain(request)
    s = request.app.state.settings
    me = b.actor()
    return {
        "version": __version__,
        "ai": bool(s.ai_url and s.ai_key),
        "sources": sorted(s.sources()),
        "accounts": bool(s.hub_secret),
        "me": {"username": me.username, "admin": me.admin} if me else None,
        "admin": b.admin(),
        "directory": request.app.state.directory is not None,
        "counts": b.counts(),
    }


class NewEntry(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    kind: str | None = Field(default=None, max_length=30)
    details: str = Field(default="", max_length=20000)
    shared: bool = False
    visibility: Visibility = "private"


class EntryPatch(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    kind: str | None = Field(default=None, max_length=30)
    details: str | None = Field(default=None, max_length=20000)
    visibility: Visibility | None = None


@router.get("/entries")
async def entries(
    request: Request,
    q: str = "",
    kind: str | None = None,
    scope: str = "all",
    status: Literal["active", "proposed"] = "active",
    limit: int = 500,
) -> list[dict]:
    near = await _near(request, q[:200])
    return _brain(request).visible(q[:200], kind, scope, max(1, min(limit, 2000)), status, near)


async def _to_directory(request: Request) -> None:
    """People the person just told Brain about go to their Directory now, not next round."""
    await request.app.state.analyzer.sync_directory({_brain(request).me()})


@router.post("/entries", status_code=201)
async def add_entry(request: Request, body: NewEntry) -> dict:
    e = _run(
        _brain(request).add,
        body.title,
        body.kind,
        body.details,
        body.shared,
        body.visibility,
        proposed=False,
    )
    if e["kind"] == "person":
        await _to_directory(request)
    return e


@router.get("/entries/{entry_id}")
async def get_entry(request: Request, entry_id: str) -> dict:
    return _run(_brain(request).detail, entry_id)


@router.get("/entries/{entry_id}/contact")
async def entry_contact(request: Request, entry_id: str) -> dict:
    """The Directory contact a person entry is linked to, read now (Brain keeps no copy)."""
    brain = _brain(request)
    e = _run(brain.entry, entry_id)
    link = brain.db.one("SELECT * FROM contact_links WHERE entry_id = ?", (entry_id,))
    reader = request.app.state.directory
    if link is None or reader is None:
        return {"available": reader is not None, "contact": None}
    try:
        who = e["owner"] if e["owner"] == brain.me() else SHARED
        contact = await reader.contact(link["contact_id"], who)
        if contact and not contact.get("photo") and contact.get("immich") and who != SHARED:
            contact["photo"] = await reader.face(link["contact_id"], who) or ""
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Couldn't reach Directory: {exc}") from exc
    return {"available": True, "contact": contact}


class ContactNames(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    names: dict[str, str] | None = None
    name_auto: bool | None = None


@router.patch("/entries/{entry_id}/contact")
async def change_contact_names(request: Request, entry_id: str, body: ContactNames) -> dict:
    """Change a person's name in parts (first, middle, last, prefix, suffix, how to say it)
    from Brain: it's kept on their Directory contact, Brain's store for names and contact
    details (ADR-0022); the next sync brings a new display name back to the entry."""
    brain = _brain(request)
    e = _run(brain.entry, entry_id, True)
    link = brain.db.one("SELECT * FROM contact_links WHERE entry_id = ?", (entry_id,))
    reader = request.app.state.directory
    if reader is None:
        raise HTTPException(409, "Directory isn't connected to Brain.")
    if link is None or e["owner"] != brain.me():
        raise HTTPException(409, "They aren't in your Directory yet. Add them there first.")
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    try:
        contact = await reader.call(
            "PATCH", f"/api/contacts/{link['contact_id']}", e["owner"], json=fields
        )
    except httpx.HTTPStatusError as exc:
        detail = exc.response.text[:200]
        raise HTTPException(exc.response.status_code, detail) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Couldn't reach Directory: {exc}") from exc
    await _to_directory(request)
    return {"available": True, "contact": contact}


@router.get("/entries/{entry_id}/face/small")
async def entry_face(request: Request, entry_id: str) -> Response:
    """A small picture of a person entry, from the Directory contact it's linked to, for
    Home's search (AMY-241)."""
    brain = _brain(request)
    e = _run(brain.entry, entry_id)
    link = brain.db.one("SELECT * FROM contact_links WHERE entry_id = ?", (entry_id,))
    reader = request.app.state.directory
    if link is None or reader is None:
        raise HTTPException(404, "There's no picture of this.")
    who = e["owner"] if e["owner"] == brain.me() else SHARED
    try:
        got = await reader.picture(link["contact_id"], who, small=True)
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Couldn't reach Directory: {exc}") from exc
    if got is None:
        raise HTTPException(404, "There's no picture of this.")
    return Response(got[0], media_type=got[1], headers={"Cache-Control": "private, max-age=3600"})


@router.get("/my-day")
async def my_day(request: Request) -> dict:
    """Home's My day (AMY-236): possible duplicates waiting for you to review. Questions stay
    in Home's own Brain box, since they need an answer."""
    return _brain(request).my_day()


@router.post("/entries/{entry_id}/contact")
async def add_to_directory(request: Request, entry_id: str) -> dict:
    """Put this person in Directory: link the matching contact, or add one to your contacts."""
    reader = request.app.state.directory
    if reader is None:
        raise HTTPException(409, "Directory isn't connected to Brain.")
    _run(_brain(request).contact_wanted, entry_id)
    try:
        contact = await reader.add_one(entry_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Couldn't reach Directory: {exc}") from exc
    return {"contact": contact}


@router.delete("/entries/{entry_id}/contact", status_code=204)
async def not_a_contact(request: Request, entry_id: str) -> Response:
    """This person isn't one to keep in Directory: unlink, and don't add them again."""
    _run(_brain(request).no_contact_please, entry_id)
    await _to_directory(request)
    return Response(status_code=204)


@router.patch("/entries/{entry_id}")
async def change_entry(request: Request, entry_id: str, body: EntryPatch) -> dict:
    e = _run(_brain(request).update, entry_id, body.model_dump())
    await _to_directory(request)
    return e


@router.delete("/entries/{entry_id}", status_code=204)
async def forget_entry(request: Request, entry_id: str) -> Response:
    _run(_brain(request).forget, entry_id)
    await _to_directory(request)
    return Response(status_code=204)


class MergeIn(BaseModel):
    into: str = Field(min_length=1, max_length=40)
    also_called: bool | None = None
    keep_details: bool = True


@router.post("/entries/{entry_id}/merge")
async def merge_entry(request: Request, entry_id: str, body: MergeIn) -> dict:
    """Fold this entry into ``into`` (the one kept, or "me" for You); undoable from Activity.
    Their contacts in Directory are merged too."""
    brain = _brain(request)
    into = body.into
    if into in ("me", "you"):
        you = brain.self_entry(brain.me())
        if you is None:
            raise HTTPException(404, "You have no entry of your own yet.")
        into = you["id"]
    kept = _run(brain.merge, entry_id, into, body.also_called, body.keep_details)
    await _to_directory(request)
    return kept


class NotPersonIn(BaseModel):
    kind: str | None = Field(default=None, max_length=40)


@router.post("/entries/{entry_id}/not-a-person")
async def not_a_person(request: Request, entry_id: str, body: NotPersonIn) -> dict:
    """It isn't a person (a character, a code name, a milestone): it becomes ``kind``, or is
    forgotten when none is given; the contact Brain added for it leaves Directory. Undoable
    from Activity (AMY-253)."""
    result = _run(_brain(request).not_a_person, entry_id, body.kind)
    await _to_directory(request)
    return result


@router.post("/entries/{entry_id}/real-person")
async def real_person(request: Request, entry_id: str) -> dict:
    """Someone Brain only read about is a real person you know: they can go to Directory."""
    e = _run(_brain(request).real_person, entry_id)
    await _to_directory(request)
    return e


@router.get("/people/review")
async def review_people(request: Request) -> list[dict]:
    """People that may not be people (or may be you), with what Brain suggests. A dry run:
    nothing changes until you act on one."""
    return _brain(request).review_people()


@router.post("/entries/{entry_id}/forget-everything")
async def forget_everything_about(request: Request, entry_id: str) -> dict:
    """Forget the entry, its links, questions about it and mentions in your other entries."""
    result = _run(_brain(request).forget_about, entry_id)
    await _to_directory(request)
    return result


@router.get("/duplicates")
async def duplicates(request: Request) -> list[dict]:
    return _brain(request).duplicates()


class NotSame(BaseModel):
    a: str = Field(min_length=1, max_length=40)
    b: str = Field(min_length=1, max_length=40)


@router.post("/duplicates/dismiss", status_code=204)
async def not_duplicates(request: Request, body: NotSame) -> Response:
    _run(_brain(request).not_duplicate, body.a, body.b)
    return Response(status_code=204)


class RelateIn(BaseModel):
    a: str = Field(min_length=1, max_length=40)
    b: str = Field(min_length=1, max_length=40)
    type: str = Field(default="related", max_length=30)


@router.post("/duplicates/relate", status_code=201)
async def relate_duplicates(request: Request, body: RelateIn) -> dict:
    """Not the same thing, but related: link ``a`` to ``b`` (part_of or related; two people
    also as family, partners, friends or colleagues, which Directory then shows too)."""
    lk = _run(_brain(request).relate, body.a, body.b, body.type)
    await _to_directory(request)
    return lk


@router.get("/search")
async def search(request: Request, q: str = "", limit: int = 20) -> list[dict]:
    """For Home's search: entries you may browse, with a snippet and where they open."""
    if not q.strip():
        return []
    near = await _near(request, q[:200])
    return _brain(request).search(q[:200], max(1, min(limit, 50)), near)


@router.get("/me/export")
async def export_mine(request: Request) -> Response:
    """Download my brain: your entries, links, sources, questions and activity as JSON."""
    body = json.dumps(_brain(request).export(), indent=2, default=str)
    return Response(
        body,
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="my-brain.json"'},
    )


@router.post("/entries/{entry_id}/accept")
async def accept_entry(request: Request, entry_id: str) -> dict:
    return _run(_brain(request).accept, entry_id)


@router.get("/graph")
async def graph(request: Request, q: str = "", kind: str | None = None, scope: str = "all") -> dict:
    return _brain(request).graph(q[:200], kind, scope, near=await _near(request, q[:200]))


class NewLink(BaseModel):
    from_: str = Field(alias="from", min_length=1, max_length=200)
    to: str = Field(min_length=1, max_length=200)
    type: str = Field(default="related", max_length=30)
    details: str = Field(default="", max_length=2000)
    since: str | None = Field(default=None, max_length=20)
    until: str | None = Field(default=None, max_length=20)
    visibility: Visibility = "private"


class LinkPatch(BaseModel):
    type: str | None = Field(default=None, max_length=30)
    details: str | None = Field(default=None, max_length=2000)
    since: str | None = Field(default=None, max_length=20)
    until: str | None = Field(default=None, max_length=20)
    visibility: Visibility | None = None


@router.post("/links", status_code=201)
async def add_link(request: Request, body: NewLink) -> dict:
    lk = _run(
        _brain(request).link,
        body.from_,
        body.to,
        body.type,
        body.details,
        body.since,
        body.until,
        body.visibility,
    )
    await _to_directory(request)
    return lk


@router.patch("/links/{link_id}")
async def change_link(request: Request, link_id: str, body: LinkPatch) -> dict:
    lk = _run(_brain(request).update_link, link_id, body.model_dump(exclude_unset=True))
    await _to_directory(request)
    return lk


@router.delete("/links/{link_id}", status_code=204)
async def remove_link(request: Request, link_id: str) -> Response:
    _run(_brain(request).unlink, link_id)
    await _to_directory(request)
    return Response(status_code=204)


@router.get("/link-types")
async def link_types(request: Request) -> list[dict]:
    return _brain(request).db.link_types()


class NewLinkType(BaseModel):
    label: str = Field(min_length=1, max_length=40)
    reverse: str = Field(default="", max_length=40)


@router.post("/link-types", status_code=201, dependencies=[Depends(_admin)])
async def add_link_type(request: Request, body: NewLinkType) -> dict:
    label = body.label.strip().lower()
    type_id = "_".join(label.split())[:30]
    db = _brain(request).db
    if db.one("SELECT 1 FROM link_types WHERE id = ?", (type_id,)):
        raise HTTPException(409, "That relationship type already exists.")
    row = {
        "id": type_id,
        "label": label,
        "reverse": body.reverse.strip().lower() or label,
        "builtin": 0,
    }
    db.insert("link_types", row)
    return row


@router.get("/questions")
async def questions(
    request: Request, status: Literal["open", "answered", "skipped"] = "open"
) -> dict:
    b = _brain(request)
    return {
        "questions": b.questions(status),
        "muted": b.muted(),
        "muted_sources": b.muted_sources(),
    }


class Answer(BaseModel):
    answer: str = Field(min_length=1, max_length=5000)


class Skip(BaseModel):
    mute: bool = False
    not_for_me: bool = False


@router.post("/questions/{qid}/answer")
async def answer(request: Request, qid: str, body: Answer) -> dict:
    result = _run(_brain(request).answer, qid, body.answer)
    await _to_directory(request)
    await _link_photos(request)
    return result


class Who(BaseModel):
    name: str = Field(default="", max_length=200)
    entry_id: str | None = Field(default=None, max_length=40)
    note: str = Field(default="", max_length=5000)
    not_known: bool = False


@router.post("/questions/{qid}/who")
async def answer_who(request: Request, qid: str, body: Who) -> dict:
    """Who someone in your photos is (AMY-279): a name or someone already in Brain, what
    they are to you, or that you don't know them."""
    b = _brain(request)
    result = _run(b.answer_who, qid, body.name, body.entry_id, body.note, body.not_known)
    await _to_directory(request)
    await _link_photos(request)
    return result


@router.get("/questions/{qid}/face")
async def question_face(request: Request, qid: str) -> dict:
    """The face a question about someone in your photos is about, read from your Immich
    through Directory; Brain keeps no copy."""
    photos = request.app.state.analyzer.photos
    if photos is None:
        return {"face": None}
    try:
        return {"face": await photos.face(qid)}
    except BrainError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    except httpx.HTTPError:
        return {"face": None}


async def _link_photos(request: Request) -> None:
    """Someone just named in a photo question: link their new contact to their face now."""
    photos = request.app.state.analyzer.photos
    if photos is None:
        return
    try:
        await photos.link_pending(_brain(request).me())
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        pass


@router.post("/questions/{qid}/again")
async def answer_again(request: Request, qid: str) -> dict:
    """Take an answer back and talk the question through again (AMY-204)."""
    return _run(request.app.state.talks.again, qid)


class TalkIn(BaseModel):
    kind: Literal["question", "entry"]
    ref: str = Field(min_length=1, max_length=40)
    text: str = Field(min_length=1, max_length=4000)


@router.get("/talks")
async def current_talk(
    request: Request, kind: Literal["question", "entry"], ref: str
) -> dict | None:
    """The open talk about a question or an entry, if there is one."""
    return _run(request.app.state.talks.current, kind, ref)


@router.post("/talks")
async def talk(request: Request, body: TalkIn) -> dict:
    """Say something to Amy about a question or an entry (AMY-203, AMY-205)."""
    try:
        return await request.app.state.talks.say(body.kind, body.ref, body.text)
    except BrainError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@router.post("/talks/{talk_id}/save")
async def save_talk(request: Request, talk_id: str) -> dict:
    """Save what Amy proposed in the talk."""
    result = _run(request.app.state.talks.apply, talk_id)
    await _to_directory(request)
    return result


@router.post("/talks/{talk_id}/drop")
async def drop_talk(request: Request, talk_id: str) -> dict:
    return _run(request.app.state.talks.drop, talk_id)


@router.post("/questions/{qid}/skip")
async def skip(request: Request, qid: str, body: Skip) -> dict:
    return _run(_brain(request).skip, qid, body.mute, body.not_for_me)


@router.post("/questions/{qid}/skip-source")
async def skip_source(request: Request, qid: str) -> dict:
    """Skip every open question from the same file or chat, and ask nothing more from it."""
    return _run(_brain(request).skip_source, qid)


class MutedSource(BaseModel):
    kind: Literal["source", "entry"]
    ref: str = Field(min_length=1, max_length=200)
    muted: bool = False


@router.put("/sources/muted")
async def mute_source(request: Request, body: MutedSource) -> list[dict]:
    return _run(_brain(request).mute_source, body.kind, body.ref, "", body.muted)


class Topic(BaseModel):
    topic: str = Field(min_length=1, max_length=60)
    muted: bool = True


@router.put("/topics/muted")
async def mute_topic(request: Request, body: Topic) -> list[str]:
    return _run(_brain(request).set_muted, body.topic, body.muted)


class RecallIn(BaseModel):
    query: str = Field(default="", max_length=8000)
    limit: int = Field(default=8, ge=1, le=30)


@router.post("/recall")
async def recall(request: Request, body: RecallIn) -> dict:
    """For the AI Platform: what Amy should know for a message, as the person she's helping."""
    near = await _near(request, body.query[:2000])
    with as_amy():
        return _brain(request).recall(body.query, body.limit, near)


class LearnEntry(BaseModel):
    title: str = Field(max_length=200)
    kind: str | None = Field(default=None, max_length=30)
    details: str = Field(default="", max_length=2000)


class LearnUpdate(BaseModel):
    id: str = Field(max_length=40)
    details: str = Field(max_length=2000)


class LearnLink(BaseModel):
    from_: str = Field(alias="from", max_length=200)
    to: str = Field(max_length=200)
    type: str = Field(default="related", max_length=30)


class LearnSource(BaseModel):
    app: str = Field(default="ai-platform", max_length=40)
    id: str | None = Field(default=None, max_length=100)
    label: str | None = Field(default=None, max_length=200)


class LearnAnswer(BaseModel):
    id: str = Field(max_length=40)
    answer: str = Field(max_length=5000)


class LearnQuestion(BaseModel):
    text: str = Field(max_length=500)
    about: str = Field(default="", max_length=200)
    topic: str = Field(default="", max_length=60)
    why: str = Field(default="", max_length=300)


class LearnIn(BaseModel):
    answered: list[LearnAnswer] = Field(default=[], max_length=5)
    add: list[LearnEntry] = Field(default=[], max_length=20)
    update: list[LearnUpdate] = Field(default=[], max_length=20)
    forget: list[str] = Field(default=[], max_length=20)
    links: list[LearnLink] = Field(default=[], max_length=20)
    questions: list[LearnQuestion] = Field(default=[], max_length=3)
    source: LearnSource | None = None


@router.post("/learn")
async def learn(request: Request, body: LearnIn) -> dict:
    """For the AI Platform: what Amy picked up in a chat, applied to the person's brain."""
    found = body.model_dump(by_alias=True)
    with as_amy():
        changes = _brain(request).learn(found, found["source"])
    if any(c["action"] in ("remembered", "updated", "proposed") for c in changes):
        await request.app.state.analyzer.sync_directory({_brain(request).me()})
    return {"changes": changes}


class Memory(BaseModel):
    text: str = Field(max_length=2000)
    category: str = Field(default="general", max_length=40)


class ImportIn(BaseModel):
    memories: list[Memory] = Field(max_length=5000)


@router.post("/import/memories")
async def import_memories(request: Request, body: ImportIn) -> dict:
    """For the AI Platform: move someone's old Memory facts into their brain, once."""
    with as_amy():
        return {
            "imported": _brain(request).import_memories([m.model_dump() for m in body.memories])
        }


@router.get("/activity")
async def activity(request: Request, limit: int = 100) -> list[dict]:
    return _brain(request).activity(max(1, min(limit, 500)))


@router.post("/activity/{activity_id}/undo")
async def undo(request: Request, activity_id: str) -> dict:
    result = _run(_brain(request).undo, activity_id)
    await _to_directory(request)
    return result


class PersonSettings(BaseModel):
    auto_analyze: bool | None = None
    ask_first: bool | None = None
    ask_photos: bool | None = None
    map_layout: Literal["grouped", "clustered", "everything"] | None = None


def _with_photos(request: Request, mine: dict) -> dict:
    """Settings, and whether Brain can ask about the people in your photos (AMY-279): with
    Directory and your Immich connected there, or what it would take."""
    photos = request.app.state.analyzer.photos
    state = photos.state_of(_brain(request).me()) if photos else {"state": "no_directory"}
    return mine | {"photos": {k: state.get(k) for k in ("state", "at", "asked", "linked")}}


@router.get("/me/settings")
async def my_settings(request: Request) -> dict:
    return _with_photos(request, _brain(request).settings())


@router.put("/me/settings")
async def save_my_settings(request: Request, body: PersonSettings) -> dict:
    b = _brain(request)
    before = b.settings().get("ask_photos", True)
    mine = b.save_settings(body.model_dump())
    if mine.get("ask_photos") and not before:
        await request.app.state.analyzer.sync_photos({b.me()}, force=True)
    return _with_photos(request, mine)


@router.get("/settings", dependencies=[Depends(_admin)])
async def settings(request: Request) -> dict:
    b = _brain(request)
    return {
        "ai_model": b.db.meta("ai_model") or "",
        "analysis": request.app.state.analyzer.status,
        "meaning": request.app.state.meaning.status,
        "sources": sorted(request.app.state.settings.sources()),
    }


class AppSettings(BaseModel):
    ai_model: str = Field(default="", max_length=200)


@router.put("/settings", dependencies=[Depends(_admin)])
async def save_settings(request: Request, body: AppSettings) -> dict:
    _brain(request).db.set_meta("ai_model", body.ai_model.strip())
    return await settings(request)


@router.get("/analyze", dependencies=[Depends(_admin)])
async def analysis(request: Request) -> dict:
    return request.app.state.analyzer.status


@router.post("/analyze", dependencies=[Depends(_admin)])
async def analyze_now(request: Request) -> dict:
    return await request.app.state.analyzer.round()


@mcp.post("/mcp")
async def mcp_post(request: Request) -> Response:
    return await request.app.state.mcp.handle(request)


@public.get("/mcp")
async def mcp_get() -> Response:
    return Response(status_code=405, headers={"Allow": "POST"})
