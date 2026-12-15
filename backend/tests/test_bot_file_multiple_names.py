"""Preserve every file query through message parsing and real search handling."""

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import pytest

from app.models.wechat_work_bot import IntranetSource, WeChatWorkBotUser
from app.services.wechat_work_bot.command_parser import CommandParser
from app.services.wechat_work_bot.message_parser import MessageParser
from app.services.wechat_work_bot.service import WeChatWorkBotService

FIRST = "terminal-drivermanager_1.0.1.1-SNAPSHOT_20261211123407.zip"
SECOND = "business_1.0.1.gateway_20261130144107.zip"


@pytest.mark.asyncio
@pytest.mark.parametrize("separator", [" ", "\n", "\r\n", "\u00a0", "\t"])
async def test_file_search_preserves_both_full_names(db_session, separator):
    db_session.add_all([
        WeChatWorkBotUser(wechat_user_id="wx-multi-file", role="viewer"),
        IntranetSource(id="multi-file-source", name="文件服务", url="http://files.test/", source_type="json", file_ttl_seconds=3600),
    ])
    await db_session.commit()
    frame = {"body": {
        "from": {"userid": "wx-multi-file"}, "msgtype": "text", "chattype": "group",
        "text": {"content": f"@同事 @AI智能助理 /file {FIRST}{separator}{SECOND}"},
    }}
    service = WeChatWorkBotService()
    service._client = AsyncMock()

    @asynccontextmanager
    async def session_context():
        yield db_session

    files = [
        {"name": FIRST, "url": f"http://files.test/{FIRST}", "size": 106 * 1024 * 1024},
        {"name": SECOND, "url": f"http://files.test/{SECOND}", "size": 1024},
        {"name": "unrelated.zip", "url": "http://files.test/unrelated.zip"},
    ]
    with (
        patch("app.services.wechat_work_bot.service.async_session", session_context),
        patch("app.services.wechat_work_bot.intranet_parser.parse_source", new=AsyncMock(return_value=files)),
        patch("app.services.wechat_work_bot.file_token.generate_file_token", return_value="fresh-test-token"),
    ):
        await service.handle_message(frame)

    service._client.reply_text.assert_not_awaited()
    response = service._client.reply_markdown.call_args.args[1]
    assert f"找到 **2** 个匹配「{FIRST} / {SECOND}」" in response
    assert f"1. **{FIRST}**" in response
    assert f"2. **{SECOND}**" in response
    assert "unrelated.zip" not in response


@pytest.mark.asyncio
async def test_create_command_keeps_multiline_description():
    context = MessageParser().extract_context({"body": {"text": {"content": "@AI智能助理 /create bug 标题\n第二行描述"}}})
    parsed = await CommandParser().parse(context)
    assert parsed.args == ["bug", "标题"]
    assert parsed.quote_context["multiline_body"] == "第二行描述"
