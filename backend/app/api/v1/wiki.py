"""Wiki / Knowledge Base API endpoints."""

import logging
import mimetypes
import os

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.models.user import User
from app.schemas.common import PaginationParams, paginated_response
from app.schemas.wiki import (
    WikiCollaboratorAdd,
    WikiCollaboratorResponse,
    WikiPageCreate,
    WikiPageResponse,
    WikiPageUpdate,
    WikiShareCreate,
)
from app.services import wiki_service
from app.services.recommendation_service import recommend_for_wiki
from app.services.temporary_bot_detail_service import TemporaryBotDetailService
from app.services.wechat_work_bot.attachment_names import (
    STORAGE_SUFFIX,
    decode_attachment_name,
    encode_attachment_name,
    normalize_attachment_name,
)
from app.utils.settings import get_frontend_url

logger = logging.getLogger("uvicorn")

router = APIRouter(prefix="/wiki", tags=["wiki"])


@router.get("/{page_id}/recommendations")
async def wiki_recommendations(
    page_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    page = await wiki_service.get_page_for_user(db, page_id, user.id, is_admin=user.role == "admin")
    if not page:
        raise HTTPException(status_code=404, detail="Wiki page not found")
    return await recommend_for_wiki(db, page, user.id, user.role == "admin")

DEFAULT_UPLOAD_SIZE = 5 * 1024 * 1024  # 5MB fallback
async def _get_upload_limit(db: AsyncSession) -> int:
    """Read wiki_upload_max_mb from settings, fall back to 5MB."""
    from app.models.settings import AppSetting
    setting = await db.get(AppSetting, "wiki_upload_max_mb")
    if setting and setting.value:
        try:
            mb = float(setting.value)
            if mb > 0:
                return int(mb * 1024 * 1024)
        except (ValueError, TypeError):
            pass
    return DEFAULT_UPLOAD_SIZE


@router.get("/upload-limit")
async def get_upload_limit(db: AsyncSession = Depends(get_db)):
    """Return the current wiki upload size limit in bytes (public)."""
    limit = await _get_upload_limit(db)
    return {"limit": limit, "limit_mb": round(limit / 1024 / 1024, 1)}


def _page_to_response(page) -> WikiPageResponse:
    """Convert a WikiPage model to WikiPageResponse schema."""
    collaborator_ids = [c.id for c in page.collaborators] if page.collaborators else []
    return WikiPageResponse(
        id=page.id,
        owner_id=page.owner_id,
        title=page.title,
        slug=page.slug,
        content=page.content,
        summary=page.summary,
        tags=page.tags,
        is_public=page.is_public,
        weight=page.weight,
        created_at=page.created_at,
        updated_at=page.updated_at,
        owner_name=page.owner.username if page.owner else "",
        owner_display_name=page.owner.display_name if page.owner else "",
        collaborator_ids=collaborator_ids,
    )


@router.get("")
async def list_wiki_pages(
    q: str | None = Query(default=None, description="Search query"),
    tab: str = Query(default="all", description="Tab filter: all|mine|collab|public"),
    tag: str | None = Query(default=None, description="Only pages carrying this tag"),
    sort: str = Query(default="updated", description="Order: updated|weight|title"),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """List wiki pages visible to the current user."""
    pagination = PaginationParams(page=page, per_page=per_page)
    pages, total = await wiki_service.get_visible_pages(
        db,
        user.id,
        is_admin=user.role == "admin",
        q=q,
        tab=tab,
        limit=pagination.per_page,
        offset=pagination.offset,
        tag=tag,
        sort=sort,
    )
    data = [_page_to_response(p) for p in pages]
    return paginated_response(data, total, pagination)


@router.get("/tags")
async def list_wiki_tags(
    tab: str = Query(default="all", description="Tab filter: all|mine|collab|public"),
    limit: int = Query(default=30, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """List the tags used by the pages visible to the current user."""
    return await wiki_service.list_tags(
        db,
        user.id,
        is_admin=user.role == "admin",
        tab=tab,
        limit=limit,
    )


@router.post("", response_model=WikiPageResponse, status_code=status.HTTP_201_CREATED)
async def create_wiki_page(
    data: WikiPageCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Create a new wiki page (owned by current user)."""
    page = await wiki_service.create_page(
        db,
        owner_id=user.id,
        title=data.title,
        content=data.content,
        summary=data.summary,
        tags=data.tags,
        is_public=data.is_public,
        weight=data.weight,
    )
    # Reload with relationships
    page = await wiki_service.get_page_by_id(db, page.id)
    return _page_to_response(page)


@router.get("/{page_id}", response_model=WikiPageResponse)
async def get_wiki_page(
    page_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Get a wiki page by ID (must be visible to user)."""
    page = await wiki_service.get_page_for_user(
        db, page_id, user.id, is_admin=user.role == "admin"
    )
    if not page:
        raise HTTPException(status_code=404, detail="Wiki page not found")
    return _page_to_response(page)


@router.post("/{page_id}/share", status_code=status.HTTP_201_CREATED)
async def create_wiki_share_link(
    page_id: str,
    data: WikiShareCreate | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Create a temporary read-only share link for a wiki page.

    Uses the same public detail page/link mechanism as the bot, including its
    24-hour default lifetime and TOC rendering.
    """
    page = await wiki_service.get_page_for_user(
        db, page_id, user.id, is_admin=user.role == "admin"
    )
    if not page:
        raise HTTPException(status_code=404, detail="Wiki page not found")

    expires_in_minutes = data.expires_in_minutes if data else 1440
    detail, raw_token = await TemporaryBotDetailService().create(
        db,
        user.id,
        page.title,
        page.summary or "",
        page.content or "",
        expires_in_minutes=expires_in_minutes,
        kind="wiki",
    )
    base = (await get_frontend_url(db)).rstrip("/")
    return {
        "url": f"{base}/#/public/bot-details/{raw_token}",
        "expires_at": detail.expires_at,
        "expires_in_minutes": expires_in_minutes,
    }


@router.put("/{page_id}", response_model=WikiPageResponse)
async def update_wiki_page(
    page_id: str,
    data: WikiPageUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Update a wiki page (owner or collaborator)."""
    page = await wiki_service.get_page_for_user(
        db, page_id, user.id, is_admin=user.role == "admin"
    )
    if not page:
        raise HTTPException(status_code=404, detail="Wiki page not found")
    if user.role != "admin" and not await wiki_service.can_edit(db, page, user.id):
        raise HTTPException(status_code=403, detail="No permission to edit this wiki page")

    page = await wiki_service.update_page(
        db,
        page,
        title=data.title,
        content=data.content,
        summary=data.summary,
        tags=data.tags,
        is_public=data.is_public,
        weight=data.weight,
    )
    # Reload with relationships
    page = await wiki_service.get_page_by_id(db, page.id)
    return _page_to_response(page)


@router.delete("/{page_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_wiki_page(
    page_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Delete a wiki page (owner or administrator)."""
    page = await wiki_service.get_page_for_user(
        db, page_id, user.id, is_admin=user.role == "admin"
    )
    if not page:
        raise HTTPException(status_code=404, detail="Wiki page not found")
    if user.role != "admin" and not wiki_service.is_owner(page, user.id):
        raise HTTPException(status_code=403, detail="Only the owner can delete this wiki page")
    await wiki_service.delete_page(db, page)


# ─── Collaborators ────────────────────────────────────────────


@router.get("/{page_id}/collaborators", response_model=list[WikiCollaboratorResponse])
async def list_collaborators(
    page_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """List collaborators of a wiki page."""
    page = await wiki_service.get_page_for_user(
        db, page_id, user.id, is_admin=user.role == "admin"
    )
    if not page:
        raise HTTPException(status_code=404, detail="Wiki page not found")
    collabs = await wiki_service.get_collaborators(db, page)
    return [WikiCollaboratorResponse(**c) for c in collabs]


@router.post("/{page_id}/collaborators", status_code=status.HTTP_201_CREATED)
async def add_collaborator(
    page_id: str,
    data: WikiCollaboratorAdd,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Add a collaborator to a wiki page (owner only)."""
    page = await wiki_service.get_page_for_user(
        db, page_id, user.id, is_admin=user.role == "admin"
    )
    if not page:
        raise HTTPException(status_code=404, detail="Wiki page not found")
    if not wiki_service.is_owner(page, user.id):
        raise HTTPException(status_code=403, detail="Only the owner can manage collaborators")

    # Verify the target user exists
    target_user = await db.get(User, data.user_id)
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found")

    # Cannot add owner as collaborator
    if data.user_id == page.owner_id:
        raise HTTPException(status_code=400, detail="Cannot add owner as collaborator")

    await wiki_service.add_collaborator(db, page, data.user_id, data.permission)
    return {"message": "Collaborator added"}


@router.delete("/{page_id}/collaborators/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_collaborator(
    page_id: str,
    user_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Remove a collaborator from a wiki page (owner only)."""
    page = await wiki_service.get_page_for_user(
        db, page_id, user.id, is_admin=user.role == "admin"
    )
    if not page:
        raise HTTPException(status_code=404, detail="Wiki page not found")
    if not wiki_service.is_owner(page, user.id):
        raise HTTPException(status_code=403, detail="Only the owner can manage collaborators")
    await wiki_service.remove_collaborator(db, page, user_id)


# ─── File Upload ──────────────────────────────────────────────


def _get_wiki_attachments_dir() -> str:
    """Get wiki attachments directory."""
    base = os.environ.get("UPLOAD_DIR") or os.environ.get("STATIC_DIR", "static")
    return os.path.join(base, "wiki_attachments")


@router.post("/upload")
async def upload_wiki_file(
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    """Upload a file (image or document) for wiki content. Limit is configurable by admin."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")

    # Check file size against dynamic limit
    max_size = await _get_upload_limit(db)
    max_mb = round(max_size / 1024 / 1024, 1)
    content = await file.read()
    if len(content) > max_size:
        raise HTTPException(status_code=413, detail=f"File size exceeds {max_mb}MB limit")

    original_name = normalize_attachment_name(file.filename)
    local_filename = f"{encode_attachment_name(original_name)}{STORAGE_SUFFIX}"
    attachments_dir = _get_wiki_attachments_dir()
    os.makedirs(attachments_dir, exist_ok=True)
    local_path = os.path.join(attachments_dir, local_filename)

    with open(local_path, "wb") as f:
        f.write(content)

    guessed_type = mimetypes.guess_type(original_name)[0] or ""
    is_image = (file.content_type or "").startswith("image/") or guessed_type.startswith("image/")
    return {
        "filename": local_filename,
        "original_name": original_name,
        "url": f"/api/v1/wiki/files/{local_filename}",
        "is_image": is_image,
        "markdown": f"![{original_name}](/api/v1/wiki/files/{local_filename})" if is_image else f"[{original_name}](/api/v1/wiki/files/{local_filename})",
    }


@router.get("/files/{filename}")
async def get_wiki_file(filename: str):
    """Download a wiki attachment file (public for markdown rendering)."""
    attachments_dir = _get_wiki_attachments_dir()
    real_dir = os.path.realpath(attachments_dir)
    filepath = os.path.realpath(os.path.join(attachments_dir, filename))
    if not filepath.startswith(real_dir + os.sep):
        raise HTTPException(status_code=400, detail="Invalid filename")
    if not os.path.exists(filepath):
        raise HTTPException(status_code=404, detail="File not found")
    original_name = decode_attachment_name(filename) or filename
    media_type = mimetypes.guess_type(original_name)[0] or "application/octet-stream"
    return FileResponse(filepath, filename=original_name, media_type=media_type)
