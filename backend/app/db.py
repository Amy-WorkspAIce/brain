"""SQLite storage: entries, relationships between them, questions, activity and settings.

``entry_sources`` records which file (app and item) contributed what to an entry, so a file read
again replaces its own part and a deleted file can be noticed. ``entry_vectors`` holds one
embedding per entry for search by meaning.

``entries.self_of`` marks the one entry in each brain that is its owner ("You").
``entries.human`` says whether a person entry is someone known to be a real person (1: they
added them, told Amy about them, answered yes, or Tasks knows them as a member) or only a name
Brain read in a document (0), which never goes to Directory (AMY-253). ``not_people`` keeps
names someone said aren't people, so Brain doesn't take them for people again.
``source_aliases`` remembers entries a source (Tasks) wrote that someone merged into another
entry, so the next sync uses the kept entry instead of making the merged one again.

``owner`` is the account an entry belongs to, or '' for the install's shared knowledge (set by
admins). ``visibility`` is 'private' (only the owner, and their Amy) or 'public' (everyone
signed in here); every entry starts private. ``status`` is 'active', or 'proposed' while it
waits for its owner to accept it (Ask before adding).
"""

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '',
    visibility TEXT NOT NULL DEFAULT 'private',
    status TEXT NOT NULL DEFAULT 'active',
    source_app TEXT,
    source_id TEXT,
    source_label TEXT,
    created_by TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS entries_by_owner ON entries(owner, updated_at);
CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
    title, details, content='entries', content_rowid='rowid'
);
CREATE TRIGGER IF NOT EXISTS entries_ai AFTER INSERT ON entries BEGIN
    INSERT INTO entries_fts(rowid, title, details) VALUES (new.rowid, new.title, new.details);
END;
CREATE TRIGGER IF NOT EXISTS entries_ad AFTER DELETE ON entries BEGIN
    INSERT INTO entries_fts(entries_fts, rowid, title, details)
    VALUES ('delete', old.rowid, old.title, old.details);
END;
CREATE TRIGGER IF NOT EXISTS entries_au AFTER UPDATE ON entries BEGIN
    INSERT INTO entries_fts(entries_fts, rowid, title, details)
    VALUES ('delete', old.rowid, old.title, old.details);
    INSERT INTO entries_fts(rowid, title, details) VALUES (new.rowid, new.title, new.details);
END;
CREATE TABLE IF NOT EXISTS links (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    from_id TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
    to_id TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
    type TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '',
    since TEXT,
    until TEXT,
    visibility TEXT NOT NULL DEFAULT 'private',
    status TEXT NOT NULL DEFAULT 'active',
    created_by TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS links_from ON links(from_id);
CREATE INDEX IF NOT EXISTS links_to ON links(to_id);
CREATE TABLE IF NOT EXISTS contact_links (
    entry_id TEXT PRIMARY KEY REFERENCES entries(id) ON DELETE CASCADE,
    owner TEXT NOT NULL,
    contact_id TEXT NOT NULL,
    name TEXT NOT NULL,
    member TEXT,
    linked_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS no_contact (
    entry_id TEXT PRIMARY KEY REFERENCES entries(id) ON DELETE CASCADE,
    owner TEXT NOT NULL,
    at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS directory_todo (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    action TEXT NOT NULL,
    contact_id TEXT NOT NULL,
    at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS contact_relations (
    link_id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    relation_id TEXT NOT NULL,
    from_contact TEXT NOT NULL,
    to_contact TEXT NOT NULL,
    type TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS link_types (
    id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    reverse TEXT NOT NULL,
    builtin INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS questions (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    text TEXT NOT NULL,
    topic TEXT NOT NULL DEFAULT '',
    about TEXT,
    why TEXT NOT NULL DEFAULT '',
    weight REAL NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'open',
    answer TEXT,
    created_at REAL NOT NULL,
    closed_at REAL
);
CREATE INDEX IF NOT EXISTS questions_by_owner ON questions(owner, status);
CREATE TABLE IF NOT EXISTS muted_topics (
    owner TEXT NOT NULL,
    topic TEXT NOT NULL COLLATE NOCASE,
    PRIMARY KEY (owner, topic)
);
CREATE TABLE IF NOT EXISTS muted_sources (
    owner TEXT NOT NULL,
    kind TEXT NOT NULL,
    ref TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (owner, kind, ref)
);
CREATE TABLE IF NOT EXISTS activity (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    at REAL NOT NULL,
    by TEXT NOT NULL,
    action TEXT NOT NULL,
    item_type TEXT NOT NULL,
    item_id TEXT NOT NULL,
    summary TEXT NOT NULL,
    before TEXT,
    after TEXT,
    undone INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS activity_by_owner ON activity(owner, at);
CREATE TABLE IF NOT EXISTS person_settings (
    owner TEXT PRIMARY KEY,
    settings TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS seen_items (
    app TEXT NOT NULL,
    item_id TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (app, item_id)
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS entry_sources (
    entry_id TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
    app TEXT NOT NULL,
    item_id TEXT NOT NULL,
    label TEXT,
    open TEXT,
    text TEXT NOT NULL DEFAULT '',
    read_at REAL NOT NULL,
    gone INTEGER NOT NULL DEFAULT 0,
    checked_at REAL,
    PRIMARY KEY (entry_id, app, item_id)
);
CREATE INDEX IF NOT EXISTS entry_sources_by_item ON entry_sources(app, item_id);
CREATE TABLE IF NOT EXISTS not_duplicates (
    owner TEXT NOT NULL,
    a TEXT NOT NULL,
    b TEXT NOT NULL,
    PRIMARY KEY (owner, a, b)
);
CREATE TABLE IF NOT EXISTS source_aliases (
    owner TEXT NOT NULL,
    app TEXT NOT NULL,
    title TEXT NOT NULL,
    kind TEXT NOT NULL,
    entry_id TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
    PRIMARY KEY (owner, app, title, kind)
);
CREATE TABLE IF NOT EXISTS talks (
    id TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    kind TEXT NOT NULL,
    ref TEXT NOT NULL,
    messages TEXT NOT NULL DEFAULT '[]',
    proposal TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS talks_by_ref ON talks(owner, kind, ref, status);
CREATE TABLE IF NOT EXISTS not_people (
    owner TEXT NOT NULL,
    name TEXT NOT NULL COLLATE NOCASE,
    at REAL NOT NULL,
    PRIMARY KEY (owner, name)
);
CREATE TABLE IF NOT EXISTS photo_people (
    owner TEXT NOT NULL,
    immich_id TEXT NOT NULL,
    entry_id TEXT NOT NULL,
    linked INTEGER NOT NULL DEFAULT 0,
    at REAL NOT NULL,
    PRIMARY KEY (owner, immich_id)
);
CREATE TABLE IF NOT EXISTS entry_vectors (
    entry_id TEXT PRIMARY KEY REFERENCES entries(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    text_hash TEXT NOT NULL,
    vector BLOB NOT NULL
);
"""

STOPWORDS = set(
    "the and are you your yours for with this that these those was were have has had does did "
    "can could would should will may might must not but any all about what when where which who "
    "whom whose why how hello hey there here today thanks thank please okay yes yeah good great "
    "fine well just really very much more most some get got make made know like want need tell "
    "give let its i'm i've you're from into out over than then them they their our his her she "
    "him also too again new now".split()
)

LINK_TYPES = [
    ("related", "related to", "related to"),
    ("part_of", "part of", "includes"),
    ("depends_on", "depends on", "needed by"),
    ("works_on", "works on", "worked on by"),
    ("works_at", "works at", "employs"),
    ("manages", "manages", "reports to"),
    ("member_of", "member of", "has member"),
    ("leads", "leads", "led by"),
    ("decided_in", "decided in", "decided"),
    ("lives_in", "lives in", "home of"),
    ("located_in", "located in", "location of"),
    ("family_of", "family of", "family of"),
    ("married_to", "married to", "married to"),
    ("dated", "dated", "dated"),
    ("friend_of", "friend of", "friend of"),
    ("knows", "knows", "knows"),
    ("owns", "owns", "owned by"),
    ("uses", "uses", "used by"),
    ("about", "about", "subject of"),
    ("source_of", "source of", "comes from"),
    ("sibling_of", "sibling of", "sibling of"),
    ("parent_of", "parent of", "child of"),
    ("partner_of", "partner of", "partner of"),
    ("works_with", "works with", "works with"),
    ("assistant_to", "assistant to", "has as assistant"),
    ("client_of", "client of", "has as client"),
    ("introduced", "introduced", "was introduced by"),
    ("attends", "attends", "attended by"),
    ("meets_with", "meets with", "meets with"),
    ("plays", "plays", "played by"),
]


def new_id() -> str:
    return uuid.uuid4().hex[:16]


class Database:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            db.executemany(
                "INSERT OR IGNORE INTO link_types (id, label, reverse, builtin) VALUES (?, ?, ?, 1)",
                LINK_TYPES,
            )
            columns = {r[1] for r in db.execute("PRAGMA table_info(links)")}
            if "source" not in columns:
                db.execute("ALTER TABLE links ADD COLUMN source TEXT")
            for table, column in (
                ("entries", "self_of"),
                ("questions", "subject"),
                ("questions", "source"),
                ("questions", "reason"),
                ("questions", "changes"),
                ("contact_links", "title"),
                ("directory_todo", "payload"),
                ("directory_todo", "brain_activity"),
                ("directory_todo", "status"),
                ("directory_todo", "result"),
            ):
                have = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
                if column not in have:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")
            have = {r[1] for r in db.execute("PRAGMA table_info(entries)")}
            if "human" not in have:
                db.execute("ALTER TABLE entries ADD COLUMN human INTEGER")
                db.execute(
                    "UPDATE entries SET human = CASE WHEN created_by = 'amy' AND ("
                    "EXISTS (SELECT 1 FROM entry_sources s WHERE s.entry_id = entries.id) OR "
                    "coalesce(source_app, '') NOT IN ('', 'ai-platform', 'brain')) THEN 0 "
                    "ELSE 1 END WHERE kind = 'person'"
                )

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def rows(self, sql: str, params: tuple | dict = ()) -> list[dict]:
        with self.connect() as db:
            return [dict(r) for r in db.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple | dict = ()) -> dict | None:
        with self.connect() as db:
            row = db.execute(sql, params).fetchone()
        return dict(row) if row else None

    def run(self, sql: str, params: tuple | dict = ()) -> int:
        with self.connect() as db:
            return db.execute(sql, params).rowcount

    def entry(self, entry_id: str) -> dict | None:
        return self.one("SELECT * FROM entries WHERE id = ?", (entry_id,))

    def link(self, link_id: str) -> dict | None:
        return self.one("SELECT * FROM links WHERE id = ?", (link_id,))

    def insert(self, table: str, row: dict) -> dict:
        cols = ", ".join(row)
        marks = ", ".join(f":{k}" for k in row)
        with self.connect() as db:
            db.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", row)
        return row

    def update(self, table: str, item_id: str, fields: dict) -> None:
        if not fields:
            return
        sets = ", ".join(f"{k} = :{k}" for k in fields)
        with self.connect() as db:
            db.execute(f"UPDATE {table} SET {sets} WHERE id = :id", fields | {"id": item_id})

    def delete(self, table: str, item_id: str) -> int:
        return self.run(f"DELETE FROM {table} WHERE id = ?", (item_id,))

    def search_ids(self, query: str, limit: int = 200) -> list[str]:
        """Entry ids whose title or details match every word (prefix matches), best first."""
        words = [w for w in "".join(c if c.isalnum() else " " for c in query).split() if w][:8]
        if not words:
            return []
        match = " ".join(f'"{w}"*' for w in words)
        rows = self.rows(
            "SELECT e.id FROM entries_fts f JOIN entries e ON e.rowid = f.rowid "
            "WHERE entries_fts MATCH ? ORDER BY bm25(entries_fts, 5.0, 1.0) LIMIT ?",
            (match, limit),
        )
        return [r["id"] for r in rows]

    def search_any(self, query: str, limit: int = 200) -> list[str]:
        """Entry ids matching any meaningful word of ``query`` (prefix matches), best first."""
        words = [
            w
            for w in "".join(c if c.isalnum() else " " for c in query.lower()).split()
            if len(w) > 2 and w not in STOPWORDS
        ][:24]
        if not words:
            return []
        match = " OR ".join(f'"{w}"*' for w in dict.fromkeys(words))
        rows = self.rows(
            "SELECT e.id FROM entries_fts f JOIN entries e ON e.rowid = f.rowid "
            "WHERE entries_fts MATCH ? ORDER BY bm25(entries_fts, 5.0, 1.0) LIMIT ?",
            (match, limit),
        )
        return [r["id"] for r in rows]

    def titles_in(self, text: str, limit: int = 50) -> list[str]:
        """Entry ids whose title appears in ``text`` (names mentioned in a message)."""
        rows = self.rows(
            "SELECT id FROM entries WHERE length(title) >= 3 AND instr(lower(?), lower(title)) > 0 "
            "ORDER BY length(title) DESC LIMIT ?",
            (text[:4000], limit),
        )
        return [r["id"] for r in rows]

    def link_types(self) -> list[dict]:
        return self.rows("SELECT * FROM link_types ORDER BY builtin DESC, label")

    def settings(self, owner: str) -> dict:
        row = self.one("SELECT settings FROM person_settings WHERE owner = ?", (owner,))
        return json.loads(row["settings"]) if row else {}

    def save_settings(self, owner: str, settings: dict) -> None:
        self.run(
            "INSERT INTO person_settings (owner, settings) VALUES (?, ?) "
            "ON CONFLICT(owner) DO UPDATE SET settings = excluded.settings",
            (owner, json.dumps(settings)),
        )

    def seen(self, app: str, item_id: str) -> float | None:
        row = self.one(
            "SELECT updated_at FROM seen_items WHERE app = ? AND item_id = ?", (app, item_id)
        )
        return row["updated_at"] if row else None

    def mark_seen(self, app: str, item_id: str, updated_at: float) -> None:
        self.run(
            "INSERT INTO seen_items (app, item_id, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(app, item_id) DO UPDATE SET updated_at = excluded.updated_at",
            (app, item_id, updated_at),
        )

    def meta(self, key: str) -> str | None:
        row = self.one("SELECT value FROM meta WHERE key = ?", (key,))
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self.run(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def now() -> float:
    return time.time()
