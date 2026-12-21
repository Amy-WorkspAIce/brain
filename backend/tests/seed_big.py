"""Fill a Brain data folder with a big made-up brain, to check the map at scale (AMY-154).

    python tests/seed_big.py <data dir> [entries=1000]

Then start Brain on that folder and open the Map. Everything goes in the install owner's brain.
"""

import random
import sys
from pathlib import Path

from app.brain import OWNER, Brain
from app.db import Database

FIRST = "Sam Kim Alex Priya Jo Lee Maria Chen Omar Ana Noah Mia Liam Zoe Ivan Ada".split()
LAST = "Lee Park Shah Diaz Novak Okafor Silva Berg Rossi Tan Haas Ito".split()
WORDS = "relaunch budget pipeline onboarding audit roadmap portal migration research summit".split()
KINDS = ["person", "project", "organization", "place", "fact", "decision", "event", "topic"]
LINKS = ["works_on", "manages", "member_of", "related", "part_of", "depends_on", "knows"]


def utf8_output() -> None:
    """Print UTF-8 whatever the console's code page, so non-ASCII text can't crash (AMY-186)."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def main() -> None:
    utf8_output()
    data = Path(sys.argv[1])
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 1000
    rnd = random.Random(7)  # noqa: S311
    brain = Brain(Database(data / "brain.db"))
    assert brain.me() == OWNER
    ids = []
    for i in range(count):
        kind = rnd.choice(KINDS)
        if kind == "person":
            title = f"{rnd.choice(FIRST)} {rnd.choice(LAST)} {i}"
        else:
            title = f"{rnd.choice(WORDS).title()} {rnd.choice(WORDS)} {i}"
        ids.append(brain.add(title, kind, f"Made up for testing ({i}).", proposed=False)["id"])
    for _ in range(int(count * 1.5)):
        a, b = rnd.sample(ids, 2)
        brain.link(a, b, rnd.choice(LINKS))
    print(f"Added {count} entries and about {int(count * 1.5)} links to {data}")


if __name__ == "__main__":
    main()
