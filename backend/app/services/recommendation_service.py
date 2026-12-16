"""Permission-aware content recommendations; no external model or stored links."""

import math
import re
from collections import Counter

from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.issue import Issue, Label, issue_labels_table
from app.models.wiki import WikiPage
from app.services.wiki_service import _visibility_filter
from app.utils.tokenizer import tokenize

# Shared page furniture, transport URLs and attachment names must not become
# evidence that two otherwise unrelated documents describe the same subject.
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_URL = re.compile(r"(?:https?://|/api/)[^\s)]+")
_GENERIC = {"问题", "需求", "知识", "文档", "页面", "处理", "方法", "解决", "方式", "the", "and", "for", "with", "this", "that", "from"}
_CANDIDATE_LIMIT = 200
_MIN_RECOMMENDATION_SCORE = 0.5


def _terms(text: str | None) -> set[str]:
    text = _LINK.sub(lambda match: "" if match.group(0).startswith("!") else match.group(1), text or "")
    text = _URL.sub(" ", text).casefold()
    return {term for term in tokenize(text) if len(term) > 1 and not term.isdigit() and term not in _GENERIC}


def _profile(title: str, summary: str = "", tags: str = "", content: str = "") -> Counter:
    # Title/tag matches carry more weight than incidental words in a long body.
    weights = Counter()
    for text, weight in ((title, 5), (tags, 5), (summary, 3), (content[:20000], 1)):
        for term in _terms(text):
            weights[term] += weight
    return weights


def _similarity(source: Counter, candidate: Counter) -> tuple[float, list[str]]:
    shared = source.keys() & candidate.keys()
    if not shared:
        return 0.0, []
    # A single common word in two longer documents is too weak a relation.
    if len(shared) < 2 and min(len(source), len(candidate)) > 2:
        return 0.0, []
    denominator = math.sqrt(sum(value ** 2 for value in source.values()) * sum(value ** 2 for value in candidate.values()))
    score = sum(source[term] * candidate[term] for term in shared) / denominator
    matches = sorted(shared, key=lambda term: (-source[term] * candidate[term], term))[:4]
    return score, matches


def _score_percent(score: float) -> int:
    # Once a raw score clears 50%, keep the displayed integer above 50 as well.
    return math.ceil(score * 100)


def _candidate_order(columns, source: Counter):
    # Filter before limiting: an older relevant page must beat recent noise.
    # Cap the SQL predicate size, preferring title and tag terms.
    terms = sorted(source, key=lambda term: (-source[term], term))[:24]
    predicates = [or_(*(func.lower(column).contains(term, autoescape=True) for column in columns)) for term in terms]
    return or_(*predicates), sum((case((predicate, 1), else_=0) for predicate in predicates), 0)


async def _wiki_recommendations(db, source, user_id, is_admin, exclude_id=None, limit=5):
    if not source:
        return []
    condition, order = _candidate_order((WikiPage.title, WikiPage.summary, WikiPage.tags, WikiPage.content), source)
    query = select(WikiPage.id, WikiPage.title, WikiPage.summary, WikiPage.tags, WikiPage.content).where(
        _visibility_filter(user_id, is_admin=is_admin), condition,
    )
    if exclude_id:
        query = query.where(WikiPage.id != exclude_id)
    rows = (await db.execute(query.order_by(order.desc(), WikiPage.updated_at.desc(), WikiPage.id).limit(_CANDIDATE_LIMIT))).all()
    items = []
    for page in rows:
        score, matches = _similarity(source, _profile(page.title, page.summary, page.tags, page.content))
        if score > _MIN_RECOMMENDATION_SCORE:
            items.append({"id": page.id, "title": page.title, "score": _score_percent(score), "matched_terms": matches})
    return sorted(items, key=lambda item: (-item["score"], item["id"]))[:limit]


async def recommend_for_wiki(
    db: AsyncSession, page: WikiPage, user_id: str, is_admin: bool, limit: int = 5,
) -> dict[str, list[dict]]:
    """Recommend other visible knowledge, plus related bugs and features."""
    source = _profile(page.title, page.summary, page.tags, page.content)
    wiki = await _wiki_recommendations(db, source, user_id, is_admin, page.id, limit)
    if not source:
        return {"wiki": wiki, "issues": []}
    # Issues are readable by all authenticated users, as in GET /issues.
    label_text = (
        select(func.group_concat(Label.name, ","))
        .select_from(issue_labels_table.join(Label, Label.id == issue_labels_table.c.label_id))
        .where(issue_labels_table.c.issue_id == Issue.id)
        .correlate(Issue).scalar_subquery()
    )
    condition, order = _candidate_order((Issue.title, Issue.description, label_text), source)
    rows = (await db.execute(
        select(Issue.id, Issue.title, Issue.description, Issue.issue_type, Issue.status, label_text.label("tags"))
        .where(condition).order_by(order.desc(), Issue.updated_at.desc(), Issue.id).limit(_CANDIDATE_LIMIT)
    )).all()
    issues = []
    for issue in rows:
        score, matches = _similarity(source, _profile(issue.title, tags=issue.tags, content=issue.description))
        if score > _MIN_RECOMMENDATION_SCORE:
            issues.append({"id": issue.id, "title": issue.title, "issue_type": issue.issue_type, "status": issue.status,
                           "score": _score_percent(score), "matched_terms": matches})
    return {"wiki": wiki, "issues": sorted(issues, key=lambda item: (-item["score"], item["id"]))[:limit]}


async def recommend_wiki_for_issue(
    db: AsyncSession, issue: Issue, user_id: str, is_admin: bool, limit: int = 5,
) -> list[dict]:
    """Respect wiki visibility even when the source issue is widely readable."""
    labels = (await db.execute(
        select(Label.name).join(issue_labels_table, Label.id == issue_labels_table.c.label_id)
        .where(issue_labels_table.c.issue_id == issue.id)
    )).scalars().all()
    source = _profile(issue.title, tags=",".join(labels), content=issue.description)
    return await _wiki_recommendations(db, source, user_id, is_admin, limit=limit)
