import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.main import app
from app.models.issue import Issue
from app.models.wiki import WikiPage
from app.services.auth import create_access_token


@pytest.mark.asyncio
async def test_personal_token_can_use_read_only_mcp_tools(db_session: AsyncSession, test_user):
    db_session.add(WikiPage(
        id="mcp-wiki", owner_id=test_user.id, title="MCP guide", slug="mcp-guide",
        content="Private wiki body", summary="AI reference", tags="ai", is_public=False,
    ))
    db_session.add(Issue(
        id="mcp-feature", title="Add MCP integration", description="AI requirement",
        issue_type="feature", status="open", priority="high", reporter_id=test_user.id,
    ))
    await db_session.flush()

    async def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    headers = {"Authorization": f"Bearer {create_access_token(test_user.id, test_user.role)}"}
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            created = await client.post("/api/v1/mcp/tokens", json={"name": "test ai"}, headers=headers)
            assert created.status_code == 201
            raw_token = created.json()["token"]
            assert raw_token.startswith("flowy_mcp_")
            assert "token_hash" not in created.json()

            mcp_headers = {"Authorization": f"Bearer {raw_token}"}
            listed = await client.post("/api/v1/mcp", json={
                "jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {},
            }, headers=mcp_headers)
            assert {tool["name"] for tool in listed.json()["result"]["tools"]} >= {
                "search_wiki", "list_wiki", "read_wiki", "search_issues", "read_issue",
            }

            searched = await client.post("/api/v1/mcp", json={
                "jsonrpc": "2.0", "id": 5, "method": "tools/call",
                "params": {"name": "search_wiki", "arguments": {"query": "Private wiki body"}},
            }, headers=mcp_headers)
            assert "MCP guide" in searched.json()["result"]["content"][0]["text"]

            wiki_list = await client.post("/api/v1/mcp", json={
                "jsonrpc": "2.0", "id": 6, "method": "tools/call",
                "params": {"name": "list_wiki", "arguments": {"query": "AI reference"}},
            }, headers=mcp_headers)
            assert '"total": 1' in wiki_list.json()["result"]["content"][0]["text"]

            result = await client.post("/api/v1/mcp", json={
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "read_wiki", "arguments": {"page_id": "mcp-wiki"}},
            }, headers=mcp_headers)
            assert "Private wiki body" in result.json()["result"]["content"][0]["text"]

            feature = await client.post("/api/v1/mcp", json={
                "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {"name": "search_issues", "arguments": {"query": "MCP", "issue_type": "feature"}},
            }, headers=mcp_headers)
            assert "Add MCP integration" in feature.json()["result"]["content"][0]["text"]

            token_id = created.json()["id"]
            revoked = await client.delete(f"/api/v1/mcp/tokens/{token_id}", headers=headers)
            assert revoked.status_code == 204
            unauthorized = await client.post("/api/v1/mcp", json={
                "jsonrpc": "2.0", "id": 4, "method": "tools/list",
            }, headers=mcp_headers)
            assert unauthorized.status_code == 401
    finally:
        app.dependency_overrides.pop(get_db, None)
