"""Personal tokens and a small read-only MCP Streamable HTTP endpoint."""

import hashlib
import json
import secrets
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.models.issue import Issue
from app.models.mcp_token import McpToken
from app.models.user import User
from app.schemas.common import PaginationParams
from app.schemas.issue import IssueFilter
from app.services import issue_service, wiki_service

router = APIRouter(prefix="/mcp", tags=["mcp"])
bearer = HTTPBearer(auto_error=False)
TOKEN_PREFIX = "flowy_mcp_"
MAX_ACTIVE_TOKENS = 10


class McpTokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def name_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Token name cannot be blank")
        return value


def _token_hash(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _token_info(token: McpToken) -> dict:
    return {
        "id": token.id,
        "name": token.name,
        "prefix": token.token_prefix,
        "created_at": token.created_at,
        "last_used_at": token.last_used_at,
        "revoked_at": token.revoked_at,
    }


@router.get("/tokens")
async def list_tokens(
    db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)
):
    result = await db.execute(
        select(McpToken).where(McpToken.user_id == user.id).order_by(McpToken.created_at.desc())
    )
    return [_token_info(token) for token in result.scalars().all()]


@router.post("/tokens", status_code=status.HTTP_201_CREATED)
async def create_token(
    body: McpTokenCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    active_count = await db.scalar(
        select(func.count(McpToken.id)).where(
            McpToken.user_id == user.id, McpToken.revoked_at.is_(None)
        )
    )
    if (active_count or 0) >= MAX_ACTIVE_TOKENS:
        raise HTTPException(status_code=400, detail="Maximum active MCP token limit reached")
    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    token = McpToken(
        user_id=user.id,
        name=body.name,
        token_hash=_token_hash(raw),
        token_prefix=raw[:20],
    )
    db.add(token)
    await db.commit()
    await db.refresh(token)
    return {**_token_info(token), "token": raw, "mcp_endpoint": "/api/v1/mcp"}


@router.delete("/tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_token(
    token_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    token = await db.scalar(
        select(McpToken).where(McpToken.id == token_id, McpToken.user_id == user.id)
    )
    if not token:
        raise HTTPException(status_code=404, detail="MCP token not found")
    if not token.revoked_at:
        token.revoked_at = datetime.now(UTC).isoformat()
        await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def get_mcp_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: AsyncSession = Depends(get_db),
) -> User:
    raw = credentials.credentials if credentials else ""
    if not raw.startswith(TOKEN_PREFIX):
        raise HTTPException(status_code=401, detail="A valid MCP bearer token is required")
    token = await db.scalar(
        select(McpToken).where(
            McpToken.token_hash == _token_hash(raw), McpToken.revoked_at.is_(None)
        )
    )
    if not token:
        raise HTTPException(status_code=401, detail="Invalid or revoked MCP token")
    user = await db.get(User, token.user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Token owner is unavailable")
    token.last_used_at = datetime.now(UTC).isoformat()
    await db.commit()
    return user


def _rpc_error(request_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _tool_result(value, is_error: bool = False) -> dict:
    return {
        "content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False, default=str)}],
        "isError": is_error,
    }


MCP_TOOLS = [
    {"name": "search_wiki", "description": "Search wiki pages visible to the token owner.", "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "list_wiki", "description": "List wiki pages visible to the token owner, optionally searching title, tags, summary, and body.", "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "page": {"type": "integer", "minimum": 1}, "per_page": {"type": "integer", "minimum": 1, "maximum": 100}}}},
    {"name": "read_wiki", "description": "Read a wiki page by ID if it is visible to the token owner.", "inputSchema": {"type": "object", "properties": {"page_id": {"type": "string"}}, "required": ["page_id"]}},
    {"name": "search_issues", "description": "Search issues and feature requests. Use issue_type=feature for requirements.", "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "issue_type": {"type": "string", "enum": ["bug", "feature"]}, "limit": {"type": "integer", "minimum": 1, "maximum": 100}}}},
    {"name": "read_issue", "description": "Read an issue or feature request by ID.", "inputSchema": {"type": "object", "properties": {"issue_id": {"type": "string"}}, "required": ["issue_id"]}},
]


async def _call_tool(name: str, args: dict, db: AsyncSession, user: User):
    if name in {"search_wiki", "list_wiki"}:
        page = max(1, int(args.get("page", 1)))
        per_page = min(100, max(1, int(args.get("per_page", 20))))
        query = str(args.get("query", "")).strip() or None
        pages, total = await wiki_service.get_visible_pages(
            db, user.id, is_admin=user.role == "admin", q=query,
            limit=per_page, offset=(page - 1) * per_page,
        )
        values = [{"id": p.id, "title": p.title, "summary": p.summary, "tags": p.tags,
                   "is_public": p.is_public, "updated_at": p.updated_at} for p in pages]
        if name == "search_wiki":
            return values
        return {"data": values, "page": page, "per_page": per_page, "total": total}

    if name == "read_wiki":
        page = await wiki_service.get_page_for_user(
            db, str(args.get("page_id", "")), user.id, is_admin=user.role == "admin"
        )
        if not page:
            raise ValueError("Wiki page not found or unavailable")
        return {"id": page.id, "title": page.title, "summary": page.summary,
                "content": page.content, "tags": page.tags, "is_public": page.is_public,
                "updated_at": page.updated_at}

    if name == "search_issues":
        issue_type = args.get("issue_type")
        if issue_type not in (None, "bug", "feature"):
            raise ValueError("issue_type must be bug or feature")
        limit = min(100, max(1, int(args.get("limit", 20))))
        filters = IssueFilter(q=str(args.get("query", "")).strip() or None, issue_type=issue_type)
        issues, total = await issue_service.list_issues(
            db, PaginationParams(page=1, per_page=limit), filters
        )
        return {"data": [{"id": i.id, "title": i.title, "description": i.description,
                           "issue_type": i.issue_type, "status": i.status, "priority": i.priority,
                           "created_at": i.created_at, "updated_at": i.updated_at} for i in issues],
                "total": total}

    if name == "read_issue":
        issue = await issue_service.get_issue(db, str(args.get("issue_id", "")))
        if not issue:
            raise ValueError("Issue not found")
        return {"id": issue.id, "title": issue.title, "description": issue.description,
                "issue_type": issue.issue_type, "status": issue.status, "priority": issue.priority,
                "created_at": issue.created_at, "updated_at": issue.updated_at,
                "assignees": [{"id": a.id, "username": a.username, "display_name": a.display_name}
                              for a in issue.assignees],
                "labels": [label.name for label in issue.labels]}

    raise ValueError(f"Unknown tool: {name}")


@router.post("")
async def mcp_endpoint(
    request: Request,
    user: User = Depends(get_mcp_user),
    db: AsyncSession = Depends(get_db),
):
    """MCP Streamable HTTP endpoint (stateless JSON responses)."""
    payload = await request.json()
    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
        return _rpc_error(payload.get("id") if isinstance(payload, dict) else None, -32600, "Invalid Request")
    request_id = payload.get("id")
    method = payload.get("method")
    if method == "notifications/initialized" and request_id is None:
        return Response(status_code=202)
    if method == "initialize":
        result = {"protocolVersion": payload.get("params", {}).get("protocolVersion", "2025-03-26"),
                  "capabilities": {"tools": {"listChanged": False}},
                  "serverInfo": {"name": "flowy", "version": "1.0.0"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": MCP_TOOLS}
    elif method == "tools/call":
        params = payload.get("params") or {}
        try:
            result = _tool_result(await _call_tool(str(params.get("name", "")), params.get("arguments") or {}, db, user))
        except (ValueError, TypeError) as exc:
            result = _tool_result({"error": str(exc)}, is_error=True)
    elif request_id is None:
        return Response(status_code=202)
    else:
        return _rpc_error(request_id, -32601, "Method not found")

    if request_id is None:
        return Response(status_code=202)
    return {"jsonrpc": "2.0", "id": request_id, "result": result}
