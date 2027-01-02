"""Application entrypoint: ``uvicorn app.main:create_app --factory``."""

import asyncio
import contextlib
import json
import logging
from contextlib import asynccontextmanager

import httpx
from amy_common.ai import AIClient
from amy_common.backup import apply_pending_restore, backup_router, sqlite_export
from amy_common.hub_accounts import HubAccounts
from amy_common.mcp import McpServer
from amy_common.notify import Courier
from amy_common.people import People
from amy_common.search import search_router
from fastapi import FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import __version__, routes, tools
from app.analyze import Analyzer
from app.brain import Brain
from app.config import Settings, get_settings
from app.db import Database
from app.directory_source import DirectoryReader
from app.inbox import BrainInbox
from app.meaning import Meaning
from app.scopes import SCOPES
from app.security import load_or_create_api_key, require_api_key
from app.talk import Talks

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def _finder(app: FastAPI):
    """Home's one search box (AMY-212): entries the person may browse, words and meaning."""

    async def find(q: str, limit: int) -> list[dict]:
        near = await app.state.meaning.nearest(q) if q.strip() else []
        return app.state.brain.search(q, limit, near)

    return find


def create_app(
    settings: Settings | None = None, http: httpx.AsyncClient | None = None, analyze: bool = True
) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        worker = asyncio.create_task(app.state.analyzer.run_forever()) if analyze else None
        asker = asyncio.create_task(app.state.inbox.run()) if analyze else None
        yield
        for task in (worker, asker):
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        await app.state.http.aclose()

    apply_pending_restore(settings.data_dir)
    app = FastAPI(title="Brain", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.api_key = load_or_create_api_key(settings)
    app.state.hub_accounts = HubAccounts(settings.data_dir / "service-accounts.db", "Brain", SCOPES)
    app.state.people = People(
        settings.data_dir / "accounts.db", settings.hub_secret, "brain", "Brain", "brn_"
    )
    app.state.http = http or httpx.AsyncClient(timeout=30)
    identity = app.state.people.identity
    app.state.brain = Brain(Database(settings.data_dir / "brain.db"), identity.owner)
    app.state.inbox = BrainInbox(app.state.brain, settings.data_dir, Courier.from_env(identity))
    app.state.ai = AIClient(settings.ai_url, settings.ai_key, app.state.http, app="Brain")
    directory = settings.directory()
    app.state.brain.directory_on = directory is not None
    app.state.directory = (
        DirectoryReader(app.state.brain, directory[0], directory[1], lambda: app.state.http)
        if directory
        else None
    )

    def people_names() -> set[str]:
        return {u["username"] for u in identity.users()}

    app.state.meaning = Meaning(app.state.brain.db, settings, lambda: app.state.http)
    app.state.analyzer = Analyzer(
        app.state.brain, settings, app.state.ai, lambda: app.state.http, people_names,
        app.state.meaning, app.state.directory,
    )  # fmt: skip
    app.state.talks = Talks(
        app.state.brain,
        app.state.ai if settings.ai_url and settings.ai_key else None,
        app.state.analyzer.pick_model,
    )
    app.state.mcp = McpServer(
        "Brain", __version__, tools.INSTRUCTIONS,
        tools.tools(app.state.brain, app.state.meaning), scopes=SCOPES,
    )  # fmt: skip

    app.add_middleware(GZipMiddleware, minimum_size=2048)
    app.include_router(
        backup_router(settings.data_dir, "brain", __version__, exporter=_exporter(app.state.brain))
    )
    app.include_router(routes.public)
    app.include_router(app.state.people.router(on_deleted=app.state.brain.delete_person))
    app.include_router(routes.router)
    app.include_router(app.state.inbox.notices.router(require_api_key, app.state.inbox.whoami))
    app.include_router(search_router("Brain", _finder(app), require_api_key, "/api/search/items"))
    app.include_router(app.state.hub_accounts.router(require_api_key))
    app.include_router(routes.mcp)
    _mount_frontend(app, settings)
    return app


def _exporter(brain: Brain):
    """The open-format export (``GET /api/export``): every entry and relationship as JSON."""

    def files():
        entries = brain.db.rows("SELECT * FROM entries ORDER BY created_at")
        links = brain.db.rows("SELECT * FROM links ORDER BY created_at")
        yield "brain.json", json.dumps({"entries": entries, "links": links}, indent=2).encode()
        yield from sqlite_export(brain.db.path)

    return files


def _mount_frontend(app: FastAPI, settings: Settings) -> None:
    """Serve the built React app, falling back to index.html for client-side routes."""
    static = settings.static_dir
    index = static / "index.html"
    if not index.exists():
        return

    if (static / "assets").is_dir():
        app.mount("/assets", ImmutableStaticFiles(directory=static / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> FileResponse:
        if path.split("/", 1)[0] in ("api", "mcp"):
            raise HTTPException(404, "Not found")
        candidate = (static / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(static.resolve()):
            return FileResponse(candidate, headers=NO_CACHE)
        return FileResponse(index, headers=NO_CACHE)


NO_CACHE = {"Cache-Control": "no-cache"}


class ImmutableStaticFiles(StaticFiles):
    """Vite bundles have content hashes in their names, so they can be cached forever."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response
