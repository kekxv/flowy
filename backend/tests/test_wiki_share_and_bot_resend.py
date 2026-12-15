"""Wiki share links and quoted-message resend behaviour for the bot."""

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.models.temporary_bot_detail import TemporaryBotDetail
from app.models.wechat_work_bot import WeChatWorkBotUser
from app.services import wiki_service
from app.services.temporary_bot_detail_service import TemporaryBotDetailService
from app.services.wechat_work_bot.service import WeChatWorkBotService


@asynccontextmanager
async def session_context(db):
    yield db


def frame(text: str = "", quote: str = "", chattype: str = "single"):
    body = {
        "from": {"userid": "wx-share"},
        "msgtype": "text",
        "chattype": chattype,
        "text": {"content": text},
    }
    if quote:
        body["quote"] = {"text": {"content": quote}}
    return {"body": body}


def _build_transport(db_session):
    from app.database import get_db
    from app.main import app

    async def override_db():
        yield db_session

    app.dependency_overrides[get_db] = override_db
    return ASGITransport(app=app, raise_app_exceptions=False)


async def _login(client: AsyncClient, username: str) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/login",
        json={"username_or_email": username, "password": "password123"},
    )
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.mark.asyncio
async def test_wiki_share_endpoint_creates_public_wiki_detail(db_session, test_user):
    page = await wiki_service.create_page(
        db_session,
        test_user.id,
        "Shareable Docker Guide",
        "## 安装\n\n运行 docker --version",
        summary="安装与验证",
        is_public=False,
    )
    transport = _build_transport(db_session)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            headers = await _login(client, test_user.username)
            response = await client.post(
                f"/api/v1/wiki/{page.id}/share", json={}, headers=headers
            )
            assert response.status_code == 201
            payload = response.json()
            assert payload["expires_in_minutes"] == 1440
            assert "/#/public/bot-details/" in payload["url"]

            token = payload["url"].rstrip("/").split("/")[-1]
            public = await client.get(f"/api/v1/public/bot-details/{token}")
            assert public.status_code == 200
            assert public.json()["kind"] == "wiki"
            assert "docker --version" in public.json()["content"]
    finally:
        from app.main import app

        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_bot_search_does_not_require_binding_or_related_users(db_session, test_user):
    await wiki_service.create_page(
        db_session,
        test_user.id,
        "Public Terminal Guide",
        "terminal body",
        is_public=True,
    )
    service = WeChatWorkBotService()
    service._client = AsyncMock()
    with patch("app.services.wechat_work_bot.service.async_session", lambda: session_context(db_session)):
        await service.handle_message(frame("/wiki Terminal"))
    response = service._client.reply_markdown.call_args.args[1]
    assert "Public Terminal Guide" in response
    assert "点击查看详情" in response
    assert service._client.reply_text.call_count == 0


@pytest.mark.asyncio
async def test_bare_acknowledgement_mentioning_bot_stays_silent(db_session):
    service = WeChatWorkBotService()
    service._client = AsyncMock()
    with patch("app.services.wechat_work_bot.service.async_session", lambda: session_context(db_session)):
        await service.handle_message(frame("@AI智能助理 收到", chattype="group"))
    assert service._client.reply_text.call_count == 0
    assert service._client.reply_markdown.call_count == 0


@pytest.mark.asyncio
async def test_quoted_detail_link_is_resent_with_a_fresh_token(db_session, test_user):
    page = await wiki_service.create_page(
        db_session, test_user.id, "Quoted Wiki", "quoted body", is_public=True
    )
    db_session.add(
        WeChatWorkBotUser(
            wechat_user_id="wx-share", role="viewer", flowy_user_id=test_user.id
        )
    )
    await db_session.commit()
    stored, raw_token = await TemporaryBotDetailService().create(
        db_session, test_user.id, page.title, "summary", page.content, kind="wiki"
    )
    quoted = (
        f"**{stored.title}**\n\n{stored.summary}\n\n"
        f"[点击查看详情](http://test/#/public/bot-details/{raw_token})"
    )
    service = WeChatWorkBotService()
    service._client = AsyncMock()
    with patch("app.services.wechat_work_bot.service.async_session", lambda: session_context(db_session)):
        await service.handle_message(frame("再发一次，那边下载后文件损坏", quote=quoted))

    response = service._client.reply_markdown.call_args.args[1]
    assert "点击查看详情" in response
    assert raw_token not in response
    details = list((await db_session.scalars(select(TemporaryBotDetail))).all())
    assert len(details) == 2
    assert all(detail.kind == "wiki" for detail in details)


@pytest.mark.asyncio
async def test_quoted_file_results_are_rerun_instead_of_echoed(db_session):
    db_session.add(WeChatWorkBotUser(wechat_user_id="wx-share", role="viewer"))
    await db_session.commit()
    quoted = (
        "📁 找到 **2** 个匹配「terminal-exam / -tmri」的文件：\n\n"
        "1. **terminal-exam-booth.zip**\n   [下载文件](http://old/download/token)"
    )
    service = WeChatWorkBotService()
    service._client = AsyncMock()
    handler = AsyncMock(return_value="📁 找到 **1** 个匹配「terminal-exam / -tmri」的文件：\n\n1. **fresh.zip**\n   [下载文件](http://new/download/token)")
    with (
        patch("app.services.wechat_work_bot.service.async_session", lambda: session_context(db_session)),
        patch("app.services.wechat_work_bot.handlers.CommandHandlers.handle_file", handler),
    ):
        await service.handle_message(frame("再发一次，那边下载后文件损坏", quote=quoted))

    handler.assert_awaited_once()
    assert handler.call_args.args[0] == ["terminal-exam", "-tmri"]
    response = service._client.reply_markdown.call_args.args[1]
    assert "fresh.zip" in response


@pytest.mark.asyncio
async def test_quoted_file_results_handle_natural_resend_wording_with_mentions(db_session):
    db_session.add(WeChatWorkBotUser(wechat_user_id="wx-share", role="viewer"))
    await db_session.commit()
    quoted = (
        "📁 找到 4 个匹配「IDInterface」的文件：\n"
        "1. IDInterface1.0.26.121120261211081617.zip"
    )
    incoming = frame("@钟凯 @AI智能助理 这个发多一次", quote=quoted, chattype="group")
    incoming["body"]["mentioned_list"] = ["wx-colleague", "bot-123"]

    service = WeChatWorkBotService()
    service._bot_id = "bot-123"
    service._client = AsyncMock()
    handler = AsyncMock(return_value="📁 找到 **1** 个匹配「IDInterface」的文件：\n\n1. **fresh.zip**")
    with (
        patch("app.services.wechat_work_bot.service.async_session", lambda: session_context(db_session)),
        patch("app.services.wechat_work_bot.handlers.CommandHandlers.handle_file", handler),
    ):
        await service.handle_message(incoming)

    handler.assert_awaited_once()
    assert handler.call_args.args[0] == ["IDInterface"]
    assert "fresh.zip" in service._client.reply_markdown.call_args.args[1]
    assert service._client.reply_text.call_count == 0
