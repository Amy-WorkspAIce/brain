"""Who counts as a person (AMY-253): only real humans are people.

Brain reads names in documents that aren't people at all (milestones like "M3", code words
like "Post", fictional characters), and guesses full names it was never told ("Alex van der
Veen" for alex). So a name read in a document is at most a question ("Is Sana a real person
you know?"), never a person on its own; bots and service accounts are accounts, not people;
and only people known to be real go to Directory.
"""

import re

HUMAN_SOURCES = {"", "ai-platform", "brain", "tasks", "directory"}
BOT = re.compile(
    r"^(claude|amy|copilot|chatgpt|gpt|gemini|assistant|bot|service)(\b|[-_ .].*)?$", re.I
)
NOT_A_NAME = re.compile(r"[\d_/\\`{}\[\]<>=@#$%^*|~]")
PARTICLES = {"van", "von", "de", "der", "den", "da", "di", "du", "la", "le", "del", "della",
             "dos", "das", "ter", "ten", "bin", "ibn", "al", "el", "st", "mc"}  # fmt: skip
YES = re.compile(
    r"^\s*(yes|yeah|yep|yup|y|sure|correct|right|they are|she is|he is|i do|of course)\b", re.I
)
NO = re.compile(
    r"^\s*(no|nope|nah|n|not a person|not real|never heard|fictional|a character|it's a|"
    r"that's a|it is a|that is a)\b",
    re.I,
)


def is_bot(name: str, role: str | None = None) -> bool:
    """A bot or service account: Tasks says so (role "bot"), or it's called like one."""
    return role == "bot" or bool(BOT.match((name or "").strip()))


def looks_like_name(title: str) -> bool:
    """Whether a title could be a person's name at all: "Sam Lee" yes; "M3", "storybook_sim",
    "API", "the build server" no."""
    words = (title or "").split()
    if not words or len(words) > 6 or NOT_A_NAME.search(title):
        return False
    first = words[0].strip(".,'\"()")
    if not first or not first[0].isupper():
        return False
    if len(first) <= 5 and first.isupper() and len(words) == 1:
        return False
    return all(w[:1].isupper() or w.casefold().strip(".") in PARTICLES for w in words)


def _tokens(text: str) -> list[str]:
    return [t for t in (w.casefold().strip(".,'\"()") for w in (text or "").split()) if t]


def may_be(name: str, username: str, own_name: str = "", loose: bool = False) -> bool:
    """Whether ``name`` looks like a guess at this person's own name: spelled from their
    username ("Alexjvan", "Alex J. Van" for alexjvan), or, ``loose`` (a name an app guessed,
    not one a person typed), their first name with made-up parts ("Alex van der Veen" for
    alex). Only ever a suggestion or a reason not to add someone new."""
    user = "".join(ch for ch in (username or "").casefold() if ch.isalnum())
    words = _tokens(name)
    own = _tokens(own_name)
    if not user or not words or words == own:
        return False
    glued = "".join(ch for ch in "".join(words) if ch.isalnum())
    if len(user) >= 4 and glued == user:
        return True
    first_name = own[0] if own else user
    first = "".join(ch for ch in words[0] if ch.isalnum())
    if loose and len(first_name) >= 3:
        if first == first_name or (len(words) == 1 and first.startswith(first_name)):
            return True
    if len(first) >= 3 and user.startswith(first) and user != first:
        rest = user.removeprefix(first)
        return any(w.strip(".") and w.strip(".") in rest for w in words[1:])
    return False


def said_yes(answer: str) -> bool | None:
    """An answer to "Is X a real person you know?": True, False, or None when unclear."""
    if NO.match(answer or ""):
        return False
    if YES.match(answer or ""):
        return True
    return None
