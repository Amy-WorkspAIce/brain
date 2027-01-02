"""What makes a question worth asking (AMY-190).

A question fills a gap only the person can fill, and its answer becomes something Brain keeps:
who someone is to them, what a project of theirs is for, a preference, a missing relationship.
So every question names the entry it is about (or the someone it would create), and Brain
turns down the rest, whoever wrote it (the document reader, chat, Amy's tools or the gap
finder): how-to and definition questions, questions about how a thing works or what a team
will decide, questions the source already answers, near-duplicates, and more than the budget.
"""

import re

MAX_OPEN = 10
PER_SOURCE = 1
EXPIRE_DAYS = 30
SETTLE_DAYS = 3
SIMILAR = 0.5
IN_SOURCE = 0.75

WORLD_KINDS = ("person", "project", "organization", "place", "thing", "event")

GENERAL = [
    re.compile(p, re.I)
    for p in (
        r"^how (?:do|can|could|should|would|will|to) (?:i|we|one)\b",
        r"^how (?:does|do|did|will|would|can|could|is|are|should|often) "
        r"(?:the|a|an|it|this|these|that|those|its|our|my|we|they)\b",
        r"^what(?:'s| is| are)? (?:the )?(?:difference|best way|best practice|recommended)\b",
        r"^what happens\b",
        r"^what (?:is|are|was|were) the (?:current |main |key |most |specific )?"
        r"(?:status|plan|timeline|roadmap|relationship|consequences?|rules?|factors?|"
        r"patterns?|constraints?|tools?|features?|decisions?|choices?)\b",
        r"^what specific\b",
        r"^what (?:tools|patterns|features|constraints)\b",
        r"^can\b(?! you tell)",
        r"^(?:is|are) (?:there|the|it|this)\b",
        r"^why (?:did|does|do|is|was|were|are|would|has|have) (?!you\b)",
        r"^when (?:will|should|exactly|does|do) (?:the|we|it|this|a|an)\b",
        r"^when exactly\b",
        r"^should we\b",
        r"^how often\b",
        r"^how (?:does|do|did|will|would|can|could) \S+ (?:\S+ )?"
        r"(?:handle|work|interact|support|ensure|decide|choose|break|deal)\b",
        r"^what (?:is|are|was|were) the\b.*\b(?:timeline|decisions?|roadmap|status|plan)\b",
        r"^what makes\b",
        r"^when (?:is|are) the\b",
        r"^will (?!you\b)",
    )
]

MOMENTARY = [
    re.compile(p, re.I)
    for p in (
        r"^(?:are|were) you (?:\S+ )?"
        r"(?:looking|trying|planning|wanting|hoping|going|meaning|about) to\b",
        r"^(?:do|did) you (?:want|need|mean|wish|plan) (?:to|me|help|a|an|the)\b",
        r"^would you like\b",
        r"^(?:are|were) you asking\b",
        r"^(?:is|was) (?:this|that|it) (?:for|about|what you)\b",
        r"^(?:can|could|shall|should) i help\b",
        r"^do you need (?:help|me|a hand)\b",
        r"\b(?:right now|at the moment|today|in this chat|just now)\?*$",
    )
]

REASONING = re.compile(
    r"\b(?:the user|this question|the person (?:asks|is asking|wants|said)|helps? (?:to )?clarify|"
    r"likely refers?|it is unclear|i (?:will|should|need to) ask)\b",
    re.I,
)
FACT_IN_WHY = re.compile(r"“([^”]+)”")

CONTACT_DETAIL = re.compile(
    r"\b(?:e-?mail(?: address)?|phone(?: number)?|mobile(?: number)?|cell(?: number)?|"
    r"(?:home |work |postal |mailing )?address|birthday|date of birth|when (?:was|is) \S+ born|"
    r"contact (?:details|info))\b",
    re.I,
)

WORD = re.compile(r"[a-z0-9]+")
STOP = set(
    "what who whom whose when where which why how does did do is are was were the and for with "
    "your you their them this that about have has from into any some can could would should "
    "will there tell more its it's our we they his her him she he".split()
)
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")

REASONS = {
    "no_about": "It isn't about anyone or anything in your world.",
    "gone": "What it was about is gone.",
    "not_yours": "It's about a decision, a document or something else that isn't yours to answer.",
    "general": "It's general knowledge or how-to, not something only you know.",
    "in_source": "The document it came from already answers it.",
    "duplicate": "Brain already asked something like it.",
    "budget": "Brain keeps only a few questions open at a time.",
    "muted": "You asked Brain not to ask about this.",
    "expired": "Nobody answered it for a month.",
    "not_for_me": "You said it wasn't for you.",
    "recheck": "It didn't pass the newer rules for questions.",
    "directory": "Contact details live in Directory, not in Brain.",
    "dont_know": "You said you didn't know.",
    "momentary": "It was about what you were doing right then, not something lasting.",
    "unconfirmed": "Brain isn't sure they're a real person you know.",
    "not_known": "You said you don't know them.",
}

PHOTO_CHECKS = ("photo_person", "photo_face", "photo_album")


def photo_check(subject: dict | None) -> bool:
    """A question about someone or an album in the person's Immich photos (AMY-279): asked
    once per Immich person or album, never merged with another by its wording."""
    return (subject or {}).get("check") in PHOTO_CHECKS


def contact_detail(text: str) -> bool:
    """Asks for an email, a phone number, an address or a birthday: Directory's to keep."""
    return bool(CONTACT_DETAIL.search(text or ""))


def words(text: str) -> set[str]:
    return {w for w in WORD.findall((text or "").lower()) if len(w) > 2} - STOP


def general(text: str) -> bool:
    """A how-to, definition or how-does-it-work question: anyone could answer it, or the
    answer is a team's decision, not a fact about the person."""
    t = " ".join((text or "").split())
    return any(p.search(t) for p in GENERAL)


def similar(a: str, b: str) -> bool:
    """The same question in other words: at least three meaningful words shared, covering
    most of the shorter one."""
    wa, wb = words(a), words(b)
    if a.strip().lower() == b.strip().lower():
        return True
    shared = len(wa & wb)
    return shared >= 3 and shared / min(len(wa), len(wb)) >= SIMILAR


def answered_in(text: str, source_text: str) -> bool:
    """Most of the question's words sit together in two neighbouring sentences of the
    source, so reading it is the answer."""
    asked = words(text)
    if len(asked) < 3 or not source_text:
        return False
    parts = [words(s) for s in SENTENCE.split(source_text) if s.strip()]
    for i in range(len(parts)):
        near = parts[i] | (parts[i + 1] if i + 1 < len(parts) else set())
        if len(asked & near) / len(asked) >= IN_SOURCE:
            return True
    return False


def momentary(text: str) -> bool:
    """About what the person was trying to do right then ("Are you looking to add cards to
    …?"): a chat request, not something Brain would keep."""
    t = " ".join((text or "").split())
    return any(p.search(t) for p in MOMENTARY)


def plain_why(why: str) -> str:
    """The reason shown with a question, written for the person. A model's own reasoning
    ("The user asks about …, this question helps clarify …") is dropped."""
    why = " ".join((why or "").split())
    return "" if REASONING.search(why) else why


def plural(word: str) -> str:
    if word.endswith(("s", "sh", "ch", "x")):
        return word + "es"
    if word == "child":
        return "children"
    return word + "s"


def listed(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def about_them(names: list[str], rel: str) -> str:
    """ "Tell me about your cat Fen." / "Tell me about your cats, Fen and Scry." """
    if len(names) == 1:
        return f"Tell me about your {rel} {names[0]}."
    return f"Tell me about your {plural(rel)}, {listed(names)}."


def where_from(q: dict, source: dict | None) -> str:
    """Where a question came from, in words: its file or chat, the fact it was found in, or
    what Brain already knew."""
    if source:
        return str(source.get("label") or source.get("app") or "")
    m = FACT_IN_WHY.search(q.get("why") or "")
    if m:
        return f"From “{m.group(1)}”"
    return "From what Brain already knows"
