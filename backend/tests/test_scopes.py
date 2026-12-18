from app.scopes import SCOPES


def test_every_route_and_tool_has_a_scope(client):
    assert SCOPES.uncovered(client.app) == []
    assert SCOPES.uncovered_tools(client.app.state.mcp.tools) == []
