# Notes for AI coding assistants

**Brain** is an Amy-WorkspAIce app: what Amy knows about people, projects and work, per person
plus shared knowledge (card AMY-124 in the AMY backlog).

- Same stack as the other suite apps: Python/FastAPI backend, React/Vite/TS frontend (the graph
  is our own SVG and force layout, no graph library), SQLite in `/data`, one container, port 8550.
- **Private by default** is the core rule. Who sees and changes what lives in one place,
  `Brain.can_see` / `Brain.can_edit` in `app/brain.py`; every route and tool goes through them.
  Owners: a username, `@owner` (the install's owner and the app key), or `""` (shared
  knowledge). Private shared knowledge is visible only inside `as_amy()` (MCP tools), never in
  the API. Add a test in `tests/test_brain.py` for any change to these rules.
- Amy's tools are in `app/tools.py` (`amy_common.mcp`). They run as the signed-in person (hub
  access tokens) inside `as_amy()`, so changes are credited to Amy and *Ask before adding*
  applies. Keep results short and errors written as advice to the model.
- Learning from work is `app/analyze.py`: it reads changed files from the other apps through
  `/api/files?recent=1` and `/api/files/{id}/text`, asks the AI Platform for JSON, and files
  entries in the editor's brain. It never loads models itself.
- A file's contribution is tracked in `entry_sources`; `Brain.read_file` replaces it on each
  read, and `analyze.check_gone` marks deleted files. Search by meaning is `app/meaning.py`
  (AI Platform `/v1/embeddings`, vectors in `entry_vectors`); everything must still work by
  words when no embedding model is installed.
- **Only real humans are people** (AMY-253, ADR-0022): the rules are `app/people.py`. A person
  entry's `human` is 1 only when someone said they're real (added them, told Amy, answered
  yes) or an app that knows accounts keeps them; names read in documents go through
  `Brain.person_named` and become questions, never people. Only `human` people go to
  Directory (`DirectoryReader.wanted`). Brain is the source of truth about people; Directory
  stores their names in parts and contact details, and Brain reads and writes them there
  rather than keeping a copy.
- The map lays out in a Web Worker (`frontend/src/layout.worker.ts`, logic in `layout.ts`).
  `backend/tests/seed_big.py <data_dir> 1000` makes a big brain to check it with.
- Every change is logged in `activity` with before/after so it can be undone; keep that true
  for new kinds of change.
- Shared code comes from `amy-common` (https://github.com/Amy-WorkspAIce/common), pinned to a
  release tag in `backend/pyproject.toml`. Fix bugs there, not with a local copy.
- Brand: follow https://github.com/Amy-WorkspAIce/brand (vendored in `frontend/src/brand` and
  `frontend/public/brand`). Name: `Amy-WorkspAIce`.
- Checks: `ruff check . && ruff format --check . && pytest` in `backend/`; `npm run build` in
  `frontend/`.
- License is AGPL-3.0-or-later (public repo); only add dependencies with compatible licenses.
- **No comments in code** (ADR-0018). Explain with clear names, and Python docstrings or JSDoc
  on declarations. A workaround, to-do or known limit goes on a card in the AMY backlog, never
  in a comment. Linter directives are fine. CI enforces it: `python scripts/no_comments.py` and
  `node ../scripts/no-comments.mjs` from `frontend/`.
- Scripts print UTF-8 (AMY-186): every Python script's entry point calls `utf8_output()` first, which reconfigures stdout and stderr to UTF-8 with `errors="replace"` (copy it from `scripts/no_comments.py`), so non-ASCII text can't crash on a Windows console or a pipe. Node scripts already write UTF-8.
