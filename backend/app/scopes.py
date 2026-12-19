"""What Brain's hub service accounts may be given: every API route and MCP tool belongs to a
scope. The main key isn't limited."""

from amy_common.hub_accounts import HubAccounts
from amy_common.scopes import NEVER, PUBLIC, TOOLS, Scope, ScopeMap

SCOPES = ScopeMap(
    [
        Scope("brain:read", "Read the brain", "Entries, relationships, questions and activity"),
        Scope(
            "brain:write",
            "Change the brain",
            "Add, edit, link and forget entries; answer questions",
        ),
    ],
    [
        *HubAccounts.RULES,
        ("POST /api/auth/*", PUBLIC),
        ("* /api/backup*", NEVER),
        ("* /api/export*", NEVER),
        ("* /api/settings*", NEVER),
        ("* /api/analyze*", NEVER),
        ("* /api/me/export", NEVER),
        ("GET /mcp", PUBLIC),
        ("POST /mcp", TOOLS),
        ("POST /api/recall", "brain:read"),
        ("GET /api/*", "brain:read"),
        ("* /api/*", "brain:write"),
    ],
    tools=[
        ("search_*", "brain:read"),
        ("read_*", "brain:read"),
        ("list_*", "brain:read"),
        ("*", "brain:write"),
    ],
)
