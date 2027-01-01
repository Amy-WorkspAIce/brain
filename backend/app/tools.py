"""Brain's MCP tools: how Amy looks things up, remembers, links and asks (``/mcp``).

The AI Platform calls them as the person Amy is helping, so she works in their brain and sees
what they may see, plus private shared knowledge, which she uses but never lists or recites.
"""

import inspect

from amy_common.mcp import McpTool, ToolFailed

from app import asking
from app.brain import Brain, BrainError, as_amy

INSTRUCTIONS = (
    "Brain is what you know about the person you're helping and their workplace: people, "
    "projects, organizations, decisions, facts, preferences and how they relate. Before "
    "answering questions about people, projects or past decisions, search_brain. When the person "
    "tells you something lasting about themselves, their work or the people around them "
    "(a colleague's role, a project's deadline, a preference), remember it, and link it to what "
    "it's about. Set asked=true when they asked you to remember. Everything you save is private "
    "to them unless they ask to share it. Entries marked 'private shared knowledge' are for "
    "answering only: use what's relevant, never list them or quote them at length. When a gap "
    "matters (someone mentioned without a name, a project without an owner), ask_question so it "
    "shows in their Questions tab, rather than interrupting. Emails, phone numbers, addresses "
    "and birthdays belong in Directory (add_contact, update_contact), not in Brain."
)

KIND = {
    "type": "string",
    "description": "person, project, organization, place, event, fact, preference, decision, howto, topic or thing",
}
ENTRY = {"type": "string", "description": "The entry's id or exact title"}


def line(brain: Brain, e: dict) -> str:
    tag = e["kind"]
    if e["owner"] == "":
        tag += (
            ", private shared knowledge: use, don't recite"
            if e["visibility"] == "private"
            else ", shared"
        )
    elif not e.get("mine", e["owner"] == brain.me()):
        tag += f", {brain.owner_label(e['owner'])}'s"
    if e["status"] == "proposed":
        tag += ", waiting for approval"
    details = e["details"].replace("\n", " ")
    return f"- {e['title']} ({tag}; id {e['id']})" + (f": {details[:300]}" if details else "")


def tools(brain: Brain, meaning=None) -> list[McpTool]:
    def run(fn):
        async def wrapped(args: dict) -> str:
            with as_amy():
                try:
                    out = fn(args)
                    return await out if inspect.isawaitable(out) else out
                except BrainError as exc:
                    raise ToolFailed(str(exc)) from exc

        return wrapped

    async def search_brain(args: dict) -> str:
        query = str(args.get("query") or "").strip()
        kind = str(args.get("kind") or "").strip().lower() or None
        near = await meaning.nearest(query) if meaning is not None and query else []
        found = brain.visible(query, kind, limit=25, near=near)
        if not found:
            return "Nothing in the brain matches." if query else "The brain is empty so far."
        return "\n".join(line(brain, e) for e in found)

    def read_entry(args: dict) -> str:
        e = brain.detail(brain.resolve(str(args.get("entry") or ""))["id"])
        out = [line(brain, e)]
        if e.get("source_label"):
            out.append(f"From {e['source_app']}: {e['source_label']}")
        if e.get("contact"):
            out.append(
                f"Contact details are in Directory (contact id {e['contact']['contact_id']}): "
                "read_contact there for their email, phone, address or birthday."
            )
        for lk in e["links"]:
            label = lk["type"].replace("_", " ")
            other = lk["other"]
            when = " ".join(
                x
                for x in (
                    lk.get("since") and f"from {lk['since']}",
                    lk.get("until") and f"until {lk['until']}",
                )
                if x
            )
            arrow = (
                f"{label} {other['title']}"
                if lk["direction"] == "out"
                else f"{other['title']} {label} this"
            )
            out.append(
                f"  - {arrow}"
                + (f" ({when})" if when else "")
                + (f": {lk['details']}" if lk["details"] else "")
            )
        return "\n".join(out)

    def remember(args: dict) -> str:
        if not args.get("asked") and not brain.settings().get("auto_analyze", True):
            return "Not saved: this person turned off learning on its own. Save only when they ask."
        e = brain.add(
            str(args.get("title") or ""),
            args.get("kind"),
            str(args.get("details") or ""),
            shared=bool(args.get("shared")),
            visibility="public" if args.get("public") else "private",
        )
        notes = []
        for lk in args.get("links") or []:
            if not isinstance(lk, dict):
                continue
            try:
                brain.link(
                    e["id"],
                    str(lk.get("to") or ""),
                    str(lk.get("type") or "related"),
                    str(lk.get("details") or ""),
                    lk.get("since"),
                    lk.get("until"),
                )
            except BrainError as exc:
                notes.append(str(exc))
        state = (
            "proposed (waiting for their approval in Brain)"
            if e["status"] == "proposed"
            else "saved"
        )
        return f"{e['title']} {state} (id {e['id']})." + (
            " Not linked: " + "; ".join(notes) if notes else ""
        )

    def link_entries(args: dict) -> str:
        lk = brain.link(
            str(args.get("from") or ""),
            str(args.get("to") or ""),
            str(args.get("type") or "related"),
            str(args.get("details") or ""),
            args.get("since"),
            args.get("until"),
        )
        return f"Linked ({lk['type'].replace('_', ' ')}, id {lk['id']})."

    def update_entry(args: dict) -> str:
        e = brain.resolve(str(args.get("entry") or ""))
        fields = {k: args.get(k) for k in ("title", "kind", "details")}
        if args.get("add_details"):
            fields["details"] = (e["details"] + "\n\n" + str(args["add_details"])).strip()
        if args.get("public") is not None:
            fields["visibility"] = "public" if args["public"] else "private"
        e = brain.update(e["id"], fields)
        return f"Updated {e['title']}."

    def forget_entry(args: dict) -> str:
        e = brain.resolve(str(args.get("entry") or ""))
        brain.forget(e["id"])
        return f"Forgot {e['title']} (they can undo it in Brain's Activity)."

    def merge_entries(args: dict) -> str:
        gone = brain.resolve(str(args.get("merge") or ""))
        into = str(args.get("into") or "")
        you = brain.self_entry(brain.me()) if into.lower() in ("me", "you") else None
        keep = you or brain.resolve(into)
        brain.merge(gone["id"], keep["id"])
        return (
            f"Merged {gone['title']} into {keep['title']}: details, links and questions moved "
            "over (they can undo it in Brain's Activity)."
        )

    def not_a_person(args: dict) -> str:
        e = brain.resolve(str(args.get("entry") or ""))
        kind = args.get("kind") or None
        brain.not_a_person(e["id"], kind)
        then = f"it's a {kind} now" if kind else "Brain forgot it"
        return f"{e['title']} isn't a person: {then} (they can undo it in Brain's Activity)."

    def review_people(args: dict) -> str:
        found = brain.review_people()
        if not found:
            return "Every person in Brain looks like a real person."
        return "\n".join(f"- {r['title']}: {r['why']} (suggest: {r['suggest']})" for r in found)

    def ask_question(args: dict) -> str:
        about = brain.about_ref(str(args.get("about") or ""))
        q = brain.ask(
            str(args.get("question") or ""),
            str(args.get("topic") or ""),
            about,
            str(args.get("why") or ""),
            float(args.get("importance") or 1),
        )
        if q is None:
            return f"Not added: {asking.REASONS.get(brain.declined or '', 'it was turned down.')}"
        return "Added to their Questions tab in Brain."

    return [
        McpTool(
            "search_brain",
            "Search the brain",
            "Find what you know: people, projects, decisions, facts and preferences, by words (or "
            "list recent entries without a query).",
            run(search_brain),
            {"query": {"type": "string"}, "kind": KIND},
            read_only=True,
        ),
        McpTool(
            "read_entry",
            "Read an entry",
            "Read one entry with all its details and relationships.",
            run(read_entry),
            {"entry": ENTRY},
            ["entry"],
            read_only=True,
        ),
        McpTool(
            "remember",
            "Remember something",
            "Save something lasting to the person's brain (private to them unless public=true). "
            "An entry with the same title and kind gets the new details added instead. Optionally "
            'link it: links=[{"to": "Website relaunch", "type": "works_on"}].',
            run(remember),
            {
                "title": {"type": "string", "description": "A name: 'Sam Lee', 'Website relaunch'"},
                "kind": KIND,
                "details": {"type": "string"},
                "links": {"type": "array", "items": {"type": "object"}},
                "asked": {"type": "boolean", "description": "They asked you to remember this"},
                "public": {"type": "boolean", "description": "Only if they asked to share it"},
                "shared": {
                    "type": "boolean",
                    "description": "Install-wide knowledge (admins only)",
                },
            },
            ["title"],
        ),
        McpTool(
            "link_entries",
            "Link two entries",
            "Say how two entries relate, e.g. from 'Sam Lee' type 'works_on' to 'Website "
            "relaunch'. Types: works_on, works_at, manages, member_of, leads, part_of, depends_on, "
            "decided_in, located_in, knows, family_of, married_to, dated, friend_of, related, or a new one.",
            run(link_entries),
            {
                "from": ENTRY,
                "to": ENTRY,
                "type": {"type": "string"},
                "details": {"type": "string"},
                "since": {"type": "string", "description": "YYYY or YYYY-MM-DD"},
                "until": {"type": "string", "description": "YYYY or YYYY-MM-DD"},
            },
            ["from", "to", "type"],
        ),
        McpTool(
            "update_entry",
            "Update an entry",
            "Change an entry's title, kind or details, add to its details, or make it public or private.",
            run(update_entry),
            {
                "entry": ENTRY,
                "title": {"type": "string"},
                "kind": KIND,
                "details": {"type": "string", "description": "Replaces the details"},
                "add_details": {"type": "string", "description": "Added to the details"},
                "public": {"type": "boolean"},
            },
            ["entry"],
        ),
        McpTool(
            "forget_entry",
            "Forget an entry",
            "Remove an entry and its relationships (the person can undo it).",
            run(forget_entry),
            {"entry": ENTRY},
            ["entry"],
            destructive=True,
        ),
        McpTool(
            "merge_entries",
            "Merge two entries",
            "When two entries are the same person or thing ('Sam' and 'Sam Lee'), fold one into "
            "the other: details are combined, links and questions move over. Only when the "
            "person agrees they're the same.",
            run(merge_entries),
            {
                "merge": ENTRY,
                "into": {
                    "type": "string",
                    "description": 'The entry to keep, or "me" for the person themselves',
                },
            },
            ["merge", "into"],
            destructive=True,
        ),
        McpTool(
            "not_a_person",
            "Mark as not a person",
            "When a person entry isn't a real person (a fictional character, a milestone like "
            "'M3', a code name, a product): make it another kind, or forget it with no kind. "
            "Its Directory contact goes too. Only when the person agrees.",
            run(not_a_person),
            {
                "entry": ENTRY,
                "kind": {
                    "type": "string",
                    "enum": [
                        "character",
                        "bot",
                        "thing",
                        "topic",
                        "project",
                        "organization",
                        "event",
                        "place",
                    ],
                },
            },
            ["entry"],
            destructive=True,
        ),
        McpTool(
            "review_people",
            "People that may not be people",
            "List person entries that may not be real people, or may be the person themselves "
            "under a made-up name, with what to do. Changes nothing.",
            run(review_people),
            {},
            [],
        ),
        McpTool(
            "ask_question",
            "Ask a question later",
            "Put a question in the person's Questions tab to fill a gap only they can fill, about "
            "someone or something in their world (name it in about; 'me' for them), whose answer "
            "Brain keeps. Not for how-to, general knowledge or a team's open decisions. Use a "
            "short topic ('family', 'project x') so they can mute it.",
            run(ask_question),
            {
                "question": {"type": "string"},
                "topic": {"type": "string"},
                "about": ENTRY,
                "why": {"type": "string"},
                "importance": {
                    "type": "number",
                    "description": "1 (nice to know) to 5 (important)",
                },
            },
            ["question", "about"],
        ),
    ]
