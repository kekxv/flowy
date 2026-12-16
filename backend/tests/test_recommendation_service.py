import pytest

from app.models.issue import Issue
from app.models.wiki import WikiPage
from app.services.recommendation_service import recommend_for_wiki, recommend_wiki_for_issue


@pytest.mark.asyncio
async def test_wiki_recommendations_find_related_pages_and_issues_with_visibility(db_session, test_user, test_admin):
    source = WikiPage(
        id="wiki-source", owner_id=test_user.id, title="驾驶证人脸识别失败处理",
        slug="source", summary="办理补证时的人脸比对失败", content="人脸识别认证失败后联系业务审核员",
        tags="驾驶证,人脸识别", is_public=False,
    )
    related = WikiPage(
        id="wiki-related", owner_id=test_user.id, title="人脸比对异常排查",
        slug="related", summary="驾驶证办理人脸比对失败排查", content="联系业务审核员确认授权",
        tags="驾驶证,认证", is_public=False,
    )
    hidden = WikiPage(
        id="wiki-hidden", owner_id=test_admin.id, title="驾驶证人脸比对失败解决",
        slug="hidden", summary="人脸认证排查", content="业务审核员授权", tags="驾驶证", is_public=False,
    )
    issue = Issue(
        id="issue-related", reporter_id=test_user.id, title="驾驶证人脸比对失败",
        description="补证换证业务认证失败，需业务审核员授权", issue_type="bug",
    )
    db_session.add_all([source, related, hidden, issue])
    await db_session.commit()

    recommendations = await recommend_for_wiki(db_session, source, test_user.id, False)

    # This related page scores 49.7%, so it stays hidden under the new threshold.
    assert recommendations["wiki"] == []
    assert [item["id"] for item in recommendations["issues"]] == ["issue-related"]


@pytest.mark.asyncio
async def test_issue_recommendations_only_include_pages_user_can_read(db_session, test_user, test_admin):
    db_session.add_all([
        WikiPage(id="public-related", owner_id=test_user.id, title="人脸识别办理失败",
                 slug="public-related", summary="驾驶证业务人脸比对", content="补证换证", tags="驾驶证", is_public=True),
        WikiPage(id="private-hidden", owner_id=test_admin.id, title="人脸识别办理失败",
                 slug="private-hidden", summary="驾驶证业务人脸比对", content="补证换证", tags="驾驶证", is_public=False),
    ])
    issue = Issue(id="issue-source", reporter_id=test_user.id, title="驾驶证人脸比对失败",
                  description="补证业务认证失败", issue_type="feature")
    db_session.add(issue)
    await db_session.commit()

    recommendations = await recommend_wiki_for_issue(db_session, issue, test_user.id, False)

    assert [page["id"] for page in recommendations] == ["public-related"]


@pytest.mark.asyncio
async def test_public_own_collaborated_and_admin_visibility(db_session, test_user, test_admin):
    from sqlalchemy import insert

    from app.models.wiki import wiki_collaborators_table

    pages = [WikiPage(id=kind, owner_id=test_admin.id, title="token refresh expired authentication",
                      slug=kind, is_public=(kind == "public")) for kind in ("public", "shared", "hidden")]
    pages.append(WikiPage(id="own", owner_id=test_user.id, title="token refresh expired authentication", slug="own"))
    issue = Issue(id="visibility-source", title="token refresh expired authentication", reporter_id=test_user.id)
    db_session.add_all([*pages, issue])
    await db_session.flush()
    await db_session.execute(insert(wiki_collaborators_table).values(wiki_id="shared", user_id=test_user.id))
    await db_session.commit()
    normal = await recommend_wiki_for_issue(db_session, issue, test_user.id, False)
    admin = await recommend_wiki_for_issue(db_session, issue, test_admin.id, True)
    assert {item["id"] for item in normal} == {"public", "shared", "own"}
    assert {item["id"] for item in admin} == {"public", "shared", "own", "hidden"}


@pytest.mark.asyncio
async def test_relevance_beats_recency_and_covers_bug_and_feature(db_session, test_user):
    source = WikiPage(id="source", owner_id=test_user.id, title="Token Refresh Expired", slug="source")
    exact = WikiPage(id="old-exact", owner_id=test_user.id, title="token refresh expired", slug="old-exact", updated_at="2020-01-01")
    partial = WikiPage(id="recent-partial", owner_id=test_user.id, title="token refresh timeout", slug="partial", updated_at="2026-12-15")
    noise = [WikiPage(id=f"noise-{i}", owner_id=test_user.id, title="Database Backup Operations", slug=f"noise-{i}", updated_at="2026-12-15") for i in range(205)]
    db_session.add_all([source, exact, partial, *noise,
        Issue(id="bug", reporter_id=test_user.id, title="token refresh expired", issue_type="bug"),
        Issue(id="feature", reporter_id=test_user.id, title="token refresh expired notification", issue_type="feature"),
    ])
    await db_session.commit()
    result = await recommend_for_wiki(db_session, source, test_user.id, False)
    assert [item["id"] for item in result["wiki"]] == ["old-exact", "recent-partial"]
    assert result["wiki"][0]["score"] > result["wiki"][1]["score"]
    assert all(item["score"] > 50 for item in result["wiki"])
    assert all(item["score"] > 50 for item in result["issues"])
    assert {item["issue_type"] for item in result["issues"]} == {"bug", "feature"}
    assert all(0 <= item["score"] <= 100 for item in result["wiki"])
    limited = await recommend_for_wiki(db_session, source, test_user.id, False, limit=1)
    assert len(limited["wiki"]) == len(limited["issues"]) == 1


@pytest.mark.asyncio
async def test_links_and_single_generic_terms_do_not_create_false_relations(db_session, test_user):
    source = WikiPage(id="source", owner_id=test_user.id, title="数据库备份磁盘不足", slug="source",
                      content="![token refresh](/api/v1/wiki/files/shared-attachment.png)")
    irrelevant = WikiPage(id="unrelated", owner_id=test_user.id, title="驾驶证认证失败", slug="unrelated",
                         content="![token refresh](/api/v1/wiki/files/shared-attachment.png)")
    empty = WikiPage(id="empty", owner_id=test_user.id, title="问题", slug="empty")
    db_session.add_all([source, irrelevant, empty])
    await db_session.commit()
    result = await recommend_for_wiki(db_session, source, test_user.id, False)
    assert result == {"wiki": [], "issues": []}
    assert await recommend_for_wiki(db_session, empty, test_user.id, False) == result


@pytest.mark.asyncio
async def test_weak_tag_only_matches_are_hidden_below_fifty_percent(db_session, test_user):
    from app.models.issue import Label

    label = Label(name="token refresh", color="#ff0000")
    issue = Issue(id="labeled", reporter_id=test_user.id, title="Custom authentication incident", labels=[label])
    page = WikiPage(id="tagged", owner_id=test_user.id, title="Session maintenance guide", tags="token refresh", slug="tagged")
    db_session.add_all([issue, page])
    await db_session.commit()
    assert await recommend_wiki_for_issue(db_session, issue, test_user.id, False) == []
    assert (await recommend_for_wiki(db_session, page, test_user.id, False))["issues"] == []


@pytest.mark.asyncio
async def test_recommendation_endpoints_reject_hidden_sources_and_missing_records(db_session, test_user, test_admin):
    from httpx import ASGITransport, AsyncClient

    from app.database import get_db
    from app.dependencies import get_current_user
    from app.main import app

    hidden = WikiPage(id="hidden", owner_id=test_admin.id, title="Token refresh expired", slug="hidden")
    public = WikiPage(id="public", owner_id=test_admin.id, title="Token refresh expired", slug="public", is_public=True)
    source = WikiPage(id="source", owner_id=test_user.id, title="Token refresh expired", slug="source")
    issue = Issue(id="source-issue", reporter_id=test_user.id, title="Token refresh expired")
    db_session.add_all([hidden, public, source, issue])
    await db_session.commit()

    async def override_db():
        yield db_session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = lambda: test_user
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/api/v1/wiki/hidden/recommendations")).status_code == 404
            assert (await client.get("/api/v1/wiki/missing/recommendations")).status_code == 404
            assert (await client.get("/api/v1/issues/missing/recommendations")).status_code == 404
            wiki_result = await client.get("/api/v1/wiki/source/recommendations")
            assert wiki_result.status_code == 200
            assert [item["id"] for item in wiki_result.json()["wiki"]] == ["public"]
            issue_result = await client.get("/api/v1/issues/source-issue/recommendations")
            assert issue_result.status_code == 200
            assert {item["id"] for item in issue_result.json()["wiki"]} == {"public", "source"}
            del app.dependency_overrides[get_current_user]
            assert (await client.get("/api/v1/wiki/source/recommendations")).status_code == 401
            assert (await client.get("/api/v1/issues/source-issue/recommendations")).status_code == 401
    finally:
        app.dependency_overrides.clear()
