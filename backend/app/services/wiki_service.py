"""Wiki / Knowledge Base service layer."""

import logging
import re
from datetime import datetime

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.user import User
from app.models.wiki import WikiPage, wiki_collaborators_table
from app.utils.tokenizer import tokenize

logger = logging.getLogger("uvicorn")


def _slugify(title: str) -> str:
    """Generate a URL-friendly slug from a title."""
    # Keep Chinese chars, alphanumeric, and hyphens
    slug = re.sub(r'[^\w一-鿿-]', '-', title.lower().strip())
    slug = re.sub(r'-+', '-', slug).strip('-')
    return slug or 'untitled'


async def _ensure_unique_slug(db: AsyncSession, owner_id: str, slug: str) -> str:
    """Ensure slug is unique within the owner's wiki pages."""
    base_slug = slug
    counter = 1
    while True:
        result = await db.execute(
            select(WikiPage.id).where(
                WikiPage.owner_id == owner_id,
                WikiPage.slug == slug,
            )
        )
        if not result.scalar_one_or_none():
            return slug
        slug = f"{base_slug}-{counter}"
        counter += 1


async def create_page(
    db: AsyncSession,
    owner_id: str,
    title: str,
    content: str = "",
    summary: str = "",
    tags: str = "",
    is_public: bool = False,
    weight: int = 0,
) -> WikiPage:
    """Create a new wiki page."""
    slug = await _ensure_unique_slug(db, owner_id, _slugify(title))
    page = WikiPage(
        owner_id=owner_id,
        title=title,
        slug=slug,
        content=content,
        summary=summary,
        tags=tags,
        is_public=is_public,
        weight=weight,
    )
    db.add(page)
    await db.commit()
    await db.refresh(page)
    return page


def _visibility_filter(user_id: str, is_admin: bool = False, tab: str = "all"):
    """Build the visibility predicate for a tab.

    Tab filters:
    - all: own + collaborated + public (all pages for administrators)
    - mine: only own pages
    - collab: only collaborated pages (not own)
    - public: only public pages (not own)
    """
    own_filter = WikiPage.owner_id == user_id
    collab_filter = WikiPage.id.in_(
        select(wiki_collaborators_table.c.wiki_id).where(
            wiki_collaborators_table.c.user_id == user_id
        )
    )
    public_filter = WikiPage.is_public == True  # noqa: E712

    if is_admin and tab == "all":
        return True
    if tab == "mine":
        return own_filter
    if tab == "collab":
        return collab_filter
    if tab == "public":
        return public_filter & ~own_filter
    return or_(own_filter, collab_filter, public_filter)


def _tag_filter(tag: str):
    """Match a single tag inside the comma-separated `tags` column."""
    normalized = tag.strip().lower()
    if not normalized:
        return None
    compact = func.replace(func.lower(WikiPage.tags), " ", "")
    return or_(
        compact == normalized,
        compact.like(f"{normalized},%"),
        compact.like(f"%,{normalized}"),
        compact.like(f"%,{normalized},%"),
    )


def _sort_key(value):
    """Normalize datetimes/strings so mixed test fixtures still sort."""
    if value is None:
        return ""
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


async def get_visible_pages(
    db: AsyncSession,
    user_id: str,
    is_admin: bool = False,
    q: str | None = None,
    tab: str = "all",  # all | mine | collab | public
    limit: int = 50,
    offset: int = 0,
    tag: str | None = None,
    sort: str = "updated",  # updated | weight | title
) -> tuple[list[WikiPage], int]:
    """Get wiki pages visible to the user, with optional search/tag/ordering.

    Search hits are ordered by relevance; otherwise `sort` applies
    (updated = newest first, weight = pinned first, title = alphabetical).
    """
    visibility = _visibility_filter(user_id, is_admin=is_admin, tab=tab)

    query = select(WikiPage).where(visibility).options(
        selectinload(WikiPage.owner),
    )
    count_query = select(func.count(WikiPage.id)).where(visibility)

    tag_filter = _tag_filter(tag) if tag else None
    if tag_filter is not None:
        query = query.where(tag_filter)
        count_query = count_query.where(tag_filter)

    if q and q.strip():
        tokens = tokenize(q)
        if not tokens:
            return [], 0
        search_filter = _searchable_wiki_page_filter(tokens)
        query = query.where(search_filter)
        count_query = count_query.where(search_filter)

    total_result = await db.execute(count_query)
    total = total_result.scalar() or 0

    result = await db.execute(query)
    pages = list(result.scalars().all())
    if q and q.strip():
        pages.sort(
            key=lambda page: (_web_relevance_score(page, tokens, q), page.weight, _sort_key(page.updated_at)),
            reverse=True,
        )
    elif sort == "title":
        pages.sort(key=lambda page: (page.title or "").lower())
    elif sort == "weight":
        pages.sort(
            key=lambda page: (page.weight or 0, _sort_key(page.updated_at)),
            reverse=True,
        )
    else:  # updated
        pages.sort(
            key=lambda page: (_sort_key(page.updated_at), page.weight or 0, page.id),
            reverse=True,
        )
    pages = pages[offset:offset + limit]
    return pages, total


async def get_page_by_slug(
    db: AsyncSession,
    owner_id: str,
    slug: str,
) -> WikiPage | None:
    """Get a wiki page by owner_id and slug."""
    result = await db.execute(
        select(WikiPage)
        .where(WikiPage.owner_id == owner_id, WikiPage.slug == slug)
        .options(selectinload(WikiPage.owner), selectinload(WikiPage.collaborators))
    )
    return result.scalar_one_or_none()


async def get_page_by_id(
    db: AsyncSession,
    page_id: str,
) -> WikiPage | None:
    """Get a wiki page by ID."""
    result = await db.execute(
        select(WikiPage)
        .where(WikiPage.id == page_id)
        .options(selectinload(WikiPage.owner), selectinload(WikiPage.collaborators))
    )
    return result.scalar_one_or_none()


async def get_page_for_user(
    db: AsyncSession,
    page_id: str,
    user_id: str | None,
    is_admin: bool = False,
) -> WikiPage | None:
    """Get a wiki page if visible to the given user.

    ``user_id=None`` means an anonymous/bot reader: only public pages qualify.
    """
    result = await db.execute(
        select(WikiPage)
        .where(WikiPage.id == page_id)
        .options(selectinload(WikiPage.owner), selectinload(WikiPage.collaborators))
    )
    page = result.scalar_one_or_none()
    if not page:
        return None
    if not is_admin and not _can_view(page, user_id):
        return None
    return page


async def update_page(
    db: AsyncSession,
    page: WikiPage,
    title: str | None = None,
    content: str | None = None,
    summary: str | None = None,
    tags: str | None = None,
    is_public: bool | None = None,
    weight: int | None = None,
) -> WikiPage:
    """Update a wiki page."""
    if title is not None:
        page.title = title
        # Regenerate slug if title changed
        new_slug = _slugify(title)
        if new_slug != page.slug:
            page.slug = await _ensure_unique_slug(db, page.owner_id, new_slug)
    if content is not None:
        page.content = content
    if summary is not None:
        page.summary = summary
    if tags is not None:
        page.tags = tags
    if is_public is not None:
        page.is_public = is_public
    if weight is not None:
        page.weight = weight
    page.updated_at = datetime.now().isoformat()
    await db.commit()
    await db.refresh(page)
    return page


async def delete_page(db: AsyncSession, page: WikiPage) -> None:
    """Delete a wiki page."""
    await db.delete(page)
    await db.commit()


# ─── Collaborator Management ────────────────────────────────


async def add_collaborator(
    db: AsyncSession,
    page: WikiPage,
    user_id: str,
    permission: str = "editor",
) -> None:
    """Add a collaborator to a wiki page."""
    # Check if already a collaborator
    result = await db.execute(
        select(wiki_collaborators_table.c.user_id).where(
            wiki_collaborators_table.c.wiki_id == page.id,
            wiki_collaborators_table.c.user_id == user_id,
        )
    )
    if result.scalar_one_or_none():
        return  # Already a collaborator

    await db.execute(
        wiki_collaborators_table.insert().values(
            wiki_id=page.id,
            user_id=user_id,
            permission=permission,
        )
    )
    await db.commit()


async def remove_collaborator(
    db: AsyncSession,
    page: WikiPage,
    user_id: str,
) -> None:
    """Remove a collaborator from a wiki page."""
    await db.execute(
        delete(wiki_collaborators_table).where(
            wiki_collaborators_table.c.wiki_id == page.id,
            wiki_collaborators_table.c.user_id == user_id,
        )
    )
    await db.commit()


async def get_collaborators(db: AsyncSession, page: WikiPage) -> list[dict]:
    """Get collaborators for a wiki page with user info."""
    result = await db.execute(
        select(
            wiki_collaborators_table.c.user_id,
            wiki_collaborators_table.c.permission,
            User.username,
            User.display_name,
        )
        .join(User, User.id == wiki_collaborators_table.c.user_id)
        .where(wiki_collaborators_table.c.wiki_id == page.id)
    )
    return [
        {
            "user_id": row.user_id,
            "username": row.username,
            "display_name": row.display_name or "",
            "permission": row.permission,
        }
        for row in result.all()
    ]


# ─── Permission Checks ──────────────────────────────────────


def _can_view(page: WikiPage, user_id: str | None) -> bool:
    """Check if user can view the page.

    ``user_id=None`` represents an anonymous bot reader, who can only see
    public pages.
    """
    if user_id is None:
        return bool(page.is_public)
    if page.owner_id == user_id:
        return True
    if page.is_public:
        return True
    # Check collaborator
    return any(c.id == user_id for c in page.collaborators)


async def _can_edit(db: AsyncSession, page: WikiPage, user_id: str) -> bool:
    """Check if user owns the page or has explicit editor permission."""
    if page.owner_id == user_id:
        return True
    result = await db.execute(
        select(wiki_collaborators_table.c.permission).where(
            wiki_collaborators_table.c.wiki_id == page.id,
            wiki_collaborators_table.c.user_id == user_id,
        )
    )
    return result.scalar_one_or_none() == "editor"


def is_owner(page: WikiPage, user_id: str) -> bool:
    return page.owner_id == user_id


async def can_edit(db: AsyncSession, page: WikiPage, user_id: str) -> bool:
    return await _can_edit(db, page, user_id)


def can_view(page: WikiPage, user_id: str | None) -> bool:
    return _can_view(page, user_id)


# ─── Bot Search ──────────────────────────────────────────────


# Minimum score threshold — pages below this are considered irrelevant noise
# (e.g. matched only on a single digit or common character). It must stay low
# enough to keep genuine field matches (title/tag/overview) now that the field
# scores are small (10 / 5 / 2).
_MIN_SCORE = 2

# Field weights when ranking non-full-title matches (higher = more important).
# The page body (content) is never searched — only curated metadata fields.
_TITLE_SCORE = 10
_TAG_SCORE = 5
_SUMMARY_SCORE = 2

# A complete/exact title match is the strongest signal and is returned directly
# (see fuzzy_search); this bonus keeps it dominant in ranked lists too.
_EXACT_TITLE_BONUS = 100


def _searchable_wiki_metadata_filter(tokens: list[str]):
    """Build the shared predicate for title, tags, and the overview summary.

    The page *body* (content) is deliberately NOT searched — only the metadata
    fields a user curates (title / tags / overview summary) contribute to results.
    """
    return or_(*[
        or_(
            WikiPage.title.ilike(f"%{token}%"),
            WikiPage.tags.ilike(f"%{token}%"),
            WikiPage.summary.ilike(f"%{token}%"),
        )
        for token in tokens
    ])


def _searchable_wiki_page_filter(tokens: list[str]):
    """Build the web UI predicate, including page body text."""
    return or_(
        _searchable_wiki_metadata_filter(tokens),
        *[WikiPage.content.ilike(f"%{token}%") for token in tokens],
    )


def _relevance_score(page: WikiPage, tokens: list[str], exact_keyword: str = "") -> int:
    """Calculate relevance score for a wiki page against search tokens.

    Only title, tags, and the overview summary are scored — the page body
    (content) is never searched. Scoring per token (short tokens with len <= 1
    count at 1/5 weight because they are too common to be useful alone):
    - Title contains token:        10
    - Tags contain token:           5
    - Overview/summary contains:    2

    A complete (exact) title match adds a substantial bonus so it always ranks
    first. Page weight is added as a final tie-breaker.
    """
    score = 0
    title_lower = page.title.strip().lower()
    tags_lower = (page.tags or "").lower()
    summary_lower = (page.summary or "").lower()

    # Complete/exact title match is the strongest signal.
    if exact_keyword and title_lower == exact_keyword.strip().lower():
        score += _EXACT_TITLE_BONUS

    for token in tokens:
        token_lower = token.lower()
        weight = 1 if len(token) <= 1 else 5

        if token_lower in title_lower:
            score += _TITLE_SCORE * weight // 5
        if token_lower in tags_lower:
            score += _TAG_SCORE * weight // 5
        if token_lower in summary_lower:
            score += _SUMMARY_SCORE * weight // 5

    # Weight bonus acts as a final tie-breaker without overpowering field matches.
    score += page.weight
    return score


def _web_relevance_score(page: WikiPage, tokens: list[str], exact_keyword: str = "") -> int:
    """Rank UI results with body matches below curated page metadata."""
    score = _relevance_score(page, tokens, exact_keyword)
    content_lower = (page.content or "").lower()
    for token in tokens:
        if token.lower() in content_lower:
            score += 1 if len(token) > 1 else 0
    return score


async def fuzzy_search(
    db: AsyncSession,
    keyword: str,
    user_id: str | None,
    related_user_ids: list[str] | None = None,
    limit: int = 10,
) -> list[WikiPage]:
    """Fuzzy search wiki pages, ranked by relevance.

    Searches every page the reader may see — their own, shared-with-them, and
    all public pages — without restricting results to users related through
    issues. ``user_id=None`` (an unbound bot user) searches public pages only.
    The page body is never searched; only title, tags, and overview summary are.

    A page whose title matches the keyword exactly is returned directly; other
    pages are ranked by relevance (title > tags > overview).
    """
    if not keyword or not keyword.strip():
        return []

    # Segment keyword with jieba (filters stop words and punctuation)
    tokens = tokenize(keyword)
    if not tokens:
        return []

    # Issue co-assignment does not grant access to another user's private wiki.
    # The parameter is kept for callers that still pass issue relations, but it
    # deliberately does not narrow (or widen) the result set.
    public_filter = WikiPage.is_public == True  # noqa: E712
    visibility_conditions = [public_filter]
    if user_id:
        visibility_conditions.extend([
            WikiPage.owner_id == user_id,
            WikiPage.id.in_(
                select(wiki_collaborators_table.c.wiki_id).where(
                    wiki_collaborators_table.c.user_id == user_id
                )
            ),
        ])
    visibility = or_(*visibility_conditions)

    # Exact/complete title match is the highest priority — return it directly,
    # regardless of weight, so the user always gets the page they named.
    keyword_clean = keyword.strip()
    exact_result = await db.execute(
        select(WikiPage)
        .where(visibility, func.lower(WikiPage.title) == keyword_clean.lower())
        .options(selectinload(WikiPage.owner))
        .order_by(WikiPage.weight.desc(), WikiPage.updated_at.desc())
        .limit(1)
    )
    exact_page = exact_result.scalar_one_or_none()
    if exact_page:
        return [exact_page]

    # Build search filter: any token matches any curated metadata field
    search_filter = _searchable_wiki_metadata_filter(tokens)

    # Fetch all matching pages
    result = await db.execute(
        select(WikiPage)
        .where(visibility, search_filter)
        .options(selectinload(WikiPage.owner))
        .order_by(WikiPage.weight.desc(), WikiPage.updated_at.desc())
        .limit(50)  # Fetch more to re-rank
    )
    pages = list(result.scalars().all())

    # Score and sort by relevance, filter out low-quality matches
    scored = [(p, _relevance_score(p, tokens, keyword_clean)) for p in pages]
    scored.sort(key=lambda x: x[1], reverse=True)
    filtered = [(p, s) for p, s in scored if s >= _MIN_SCORE]

    if not filtered:
        return []

    # If the runner-up is less than one third of the top score, the top result is a
    # clear winner — return only it. Otherwise return the normal list so the
    # user can pick from multiple candidates.
    if len(filtered) >= 2 and filtered[1][1] < filtered[0][1] / 3:
        return [filtered[0][0]]

    return [p for p, _ in filtered[:limit]]


async def search_for_bot(
    db: AsyncSession,
    keyword: str,
    bot_user_id: str | None,
    related_user_ids: list[str] | None = None,
) -> dict:
    """Search wiki for bot with priority: related users' wiki > public wiki.

    Segments *keyword* with jieba and matches any token in title, tags, or summary.
    Returns dict with keys:
    - related: list of pages from related users
    - public: list of public pages
    """
    tokens = tokenize(keyword)
    if not tokens:
        return {"related": [], "public": []}

    search_filter = _searchable_wiki_metadata_filter(tokens)

    related_pages: list[WikiPage] = []
    public_pages: list[WikiPage] = []

    # 1. Related pages must still satisfy the normal wiki visibility rules.
    if related_user_ids:
        result = await db.execute(
            select(WikiPage)
            .where(
                search_filter,
                WikiPage.owner_id.in_(related_user_ids),
                or_(
                    WikiPage.is_public.is_(True),
                    WikiPage.owner_id == bot_user_id,
                    WikiPage.id.in_(select(wiki_collaborators_table.c.wiki_id).where(
                        wiki_collaborators_table.c.user_id == bot_user_id,
                    )),
                ),
            )
            .options(selectinload(WikiPage.owner))
            .order_by(WikiPage.updated_at.desc())
            .limit(10)
        )
        related_pages = list(result.scalars().all())

    # 2. Search public wiki (exclude related user pages to avoid duplicates)
    public_query = select(WikiPage).where(
        search_filter,
        WikiPage.is_public == True,  # noqa: E712
    ).options(selectinload(WikiPage.owner))

    if related_user_ids:
        public_query = public_query.where(~WikiPage.owner_id.in_(related_user_ids))

    result = await db.execute(
        public_query.order_by(WikiPage.updated_at.desc()).limit(10)
    )
    public_pages = list(result.scalars().all())

    return {
        "related": related_pages,
        "public": public_pages,
    }


async def get_recent_pages_for_bot(
    db: AsyncSession,
    user_id: str | None,
    limit: int = 10,
) -> list[WikiPage]:
    """Get recent wiki pages visible to the reader (for bot listing).

    ``user_id=None`` lists public pages only.
    """
    public_filter = WikiPage.is_public == True  # noqa: E712
    if user_id:
        own_filter = WikiPage.owner_id == user_id
        collab_filter = WikiPage.id.in_(
            select(wiki_collaborators_table.c.wiki_id).where(
                wiki_collaborators_table.c.user_id == user_id
            )
        )
        visibility = or_(own_filter, collab_filter, public_filter)
    else:
        visibility = public_filter

    result = await db.execute(
        select(WikiPage)
        .where(visibility)
        .options(selectinload(WikiPage.owner))
        .order_by(WikiPage.updated_at.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def list_tags(
    db: AsyncSession,
    user_id: str,
    is_admin: bool = False,
    tab: str = "all",
    limit: int = 30,
) -> list[dict]:
    """Aggregate the tags used by pages visible to the user."""
    visibility = _visibility_filter(user_id, is_admin=is_admin, tab=tab)
    result = await db.execute(select(WikiPage.tags).where(visibility))
    counts: dict[str, int] = {}
    for (raw,) in result.all():
        if not raw:
            continue
        for part in raw.split(","):
            tag = part.strip()
            if tag:
                counts[tag] = counts.get(tag, 0) + 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0].lower()))
    return [{"tag": tag, "count": count} for tag, count in ordered[:limit]]
