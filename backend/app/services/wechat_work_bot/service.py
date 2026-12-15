"""WeChat Work bot main service orchestrator."""

import json
import logging
import re
import time
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import decrypt_token
from app.database import async_session
from app.models.wechat_work_bot import (
    WeChatWorkBotConfig,
    WeChatWorkBotLog,
    WeChatWorkBotUser,
)
from app.services.wechat_work_bot.client import WeChatWorkBotClient
from app.services.wechat_work_bot.command_parser import (
    COMMANDS,
    CommandParser,
    check_permission,
)
from app.services.wechat_work_bot.handlers import CommandHandlers
from app.services.wechat_work_bot.message_parser import MessageParser

logger = logging.getLogger("uvicorn")

# WeChat Work markdown message size limit (bytes)
WECOM_MSG_MAX_BYTES = 20480


def split_for_wecom(text: str, max_bytes: int = WECOM_MSG_MAX_BYTES) -> list[str]:
    """Split text into chunks that fit WeChat Work message size limit.

    Merges paragraphs together as much as possible without exceeding max_bytes.
    Single paragraphs that exceed the limit are hard-split by byte boundary.
    """
    if len(text.encode("utf-8")) <= max_bytes:
        return [text]

    paragraphs = text.split("\n\n")
    chunks: list[str] = []
    current = ""

    for para in paragraphs:
        candidate = f"{current}\n\n{para}".strip() if current else para
        if len(candidate.encode("utf-8")) <= max_bytes:
            current = candidate
        else:
            if current:
                chunks.append(current)
            # Single paragraph too long: hard-split by bytes
            if len(para.encode("utf-8")) > max_bytes:
                encoded = para.encode("utf-8")
                pos = 0
                while pos < len(encoded):
                    end = min(pos + max_bytes, len(encoded))
                    while end < len(encoded) and encoded[end] & 0xC0 == 0x80:
                        end -= 1
                    if end <= pos:
                        raise ValueError("max_bytes is too small for a UTF-8 character")
                    chunk = encoded[pos:end].decode("utf-8")
                    if chunk:
                        chunks.append(chunk)
                    pos = end
                current = ""
            else:
                current = para

    if current:
        chunks.append(current)

    return chunks


# Short acknowledgements that do not need a bot reply, even when the user
# accidentally @-mentions the bot (e.g. "@assistant 收到").
_ACK_TOKENS = tuple(sorted({
    "收到", "收到啦", "收到了", "好的", "好滴", "好嘞", "好的吧", "好",
    "行", "可以", "嗯", "嗯嗯", "哦", "知道了", "知了", "明白了", "明白",
    "了解了", "了解", "谢谢", "谢谢你", "谢了", "辛苦了", "辛苦",
    "ok", "okay", "thx", "thanks", "thankyou", "👌", "👍", "🙏",
}, key=len, reverse=True))

_RESEND_HINTS = (
    "再发", "重发", "重新发", "再传", "重新传", "再给一次", "再给我",
    "再发一次", "再发下", "再发一遍", "发多一次", "多发一次", "发一下",
    "文件损坏", "下载损坏", "下载失败", "下载不了", "下载有问题",
    "打不开", "链接失效", "重新生成", "再生成",
)

# Patterns that identify content previously produced by this bot. They are only
# used when the user explicitly asks for a resend, never for ordinary messages.
_BOT_OUTPUT_PATTERNS = (
    re.compile(r"\[点击查看详情\]\("),
    re.compile(r"\[[^\]]*下载[^\]]*\]\("),
    re.compile(r"找到\s*\*{0,2}\d+\*{0,2}\s*个匹配"),
    re.compile(r"匹配[「\"][^」\"\n]+[」\"]的文件"),
    re.compile(r"知识库搜索结果"),
    re.compile(r"最近的知识库页面"),
    re.compile(r"软件版本总览"),
    re.compile(r"软件版本查询结果"),
    re.compile(r"问题列表"),
    re.compile(r"问题统计"),
)


def is_acknowledgement(text: str) -> bool:
    """Return True for short acknowledgements such as "收到" or "好的"."""
    if not text or not text.strip():
        return False
    normalized = re.sub(r"[\s。.!！~～,，、:：;；…]+", "", text).lower()
    for token in _ACK_TOKENS:
        normalized = normalized.replace(token, "")
    return normalized == ""


def is_resend_request(text: str) -> bool:
    """Return True when the user asks for previously sent content again."""
    lowered = (text or "").lower()
    return any(hint in lowered for hint in _RESEND_HINTS)


def looks_like_bot_output(text: str) -> bool:
    """Heuristically check whether quoted content came from the bot."""
    if not text:
        return False
    return any(pattern.search(text) for pattern in _BOT_OUTPUT_PATTERNS)


class WeChatWorkBotService:
    """Manages the WeChat Work bot lifecycle and message processing."""

    def __init__(self):
        self._client: WeChatWorkBotClient | None = None
        self._running = False
        self._started_at: float = 0
        self._bot_id: str = ""
        self._ai_enabled: bool = False
        self._ai_config: dict | None = None
        # Pending assignments: wechat_user_id -> {assignee_name, issues: [(id, title), ...]}
        self._pending_assignments: dict[str, dict] = {}
        # Pending wiki selection: wechat_user_id -> [page_ids]
        self._pending_wiki: dict[str, list[str]] = {}

    async def start(self, bot_id: str, secret: str, ai_enabled: bool = False, ai_config: dict | None = None) -> None:
        """Start the bot with given credentials."""
        if self._running:
            await self.stop()

        self._bot_id = bot_id
        self._ai_enabled = ai_enabled
        self._ai_config = ai_config
        self._client = WeChatWorkBotClient(bot_id, secret)
        self._client.on_message(self.handle_message)

        try:
            await self._client.start()
            self._running = True
            self._started_at = time.time()
            logger.info(f"WeChat Work bot started (bot_id={bot_id[:8]}...)")
        except Exception as e:
            logger.error(f"Failed to start bot: {e}")
            self._running = False
            raise

    async def stop(self) -> None:
        """Stop the bot."""
        if self._client:
            await self._client.stop()
            self._client = None
        self._running = False
        self._started_at = 0
        logger.info("WeChat Work bot stopped")

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def uptime_seconds(self) -> float:
        if self._started_at:
            return time.time() - self._started_at
        return 0

    async def handle_message(self, frame: dict) -> None:
        """Process an incoming message from WeChat Work."""
        # Debug: log full frame structure
        logger.debug(f"Full frame keys: {list(frame.keys())}")
        if "headers" in frame:
            logger.debug(f"Frame headers: {frame['headers']}")

        msg_parser = MessageParser()
        cmd_parser = CommandParser(ai_enabled=self._ai_enabled, ai_config=self._ai_config)

        # 1. Extract message context (including quoted content)
        msg_ctx = msg_parser.extract_context(frame)

        # Allow text, quoted content, or image messages
        frame_body = frame.get("body", {}) if isinstance(frame, dict) else {}
        msgtype = frame_body.get("msgtype", "")
        if not msg_ctx.text and not msg_ctx.quoted_content and msgtype not in ("image", "mixed"):
            return

        wechat_user_id = msg_ctx.from_userid
        if not wechat_user_id:
            logger.warning("Received message without userid")
            return

        chattype = msg_ctx.chattype
        logger.debug(f"Message from {wechat_user_id} (chattype={chattype}): {msg_ctx.text[:50]}...")

        # 2. Look up bot user mapping
        async with async_session() as db:
            bot_user = await self._get_bot_user(db, wechat_user_id)

            # Continuations must pass the same current permissions as commands.
            if msg_ctx.text.strip().isdigit():
                pending_command = (
                    "assign" if wechat_user_id in self._pending_assignments else
                    "wiki" if wechat_user_id in self._pending_wiki else None
                )
                if pending_command:
                    cmd_def = COMMANDS.get(pending_command, {})
                    allowed = bool(bot_user and check_permission(bot_user.role, pending_command))
                    if not allowed and not cmd_def.get("allow_unregistered"):
                        self._pending_assignments.pop(wechat_user_id, None)
                        self._pending_wiki.pop(wechat_user_id, None)
                        if self._client:
                            await self._client.reply_text(frame, "⚠️ 当前没有权限继续此操作，请重新查询或联系管理员。")
                        return

            # 2.5. Check for pending assignment numeric reply
            if wechat_user_id in self._pending_assignments:
                pending = self._pending_assignments[wechat_user_id]
                text = msg_ctx.text.strip()
                if text.isdigit():
                    idx = int(text) - 1 if text.isascii() and len(text) <= 3 else -1
                    issues = pending.get("issues", [])
                    if 0 <= idx < len(issues):
                        issue_id = issues[idx][0]
                        assignee_name = pending.get("assignee_name", "")
                        # Complete the assignment
                        handlers = CommandHandlers(db, bot_user, wechat_user_id, client=self._client, frame=frame)
                        try:
                            response = await handlers._complete_assign(issue_id, assignee_name)
                            if self._client:
                                await self._client.reply_markdown(frame, response)
                            await self._log_command(
                                db, wechat_user_id, bot_user.flowy_user_id if bot_user else None,
                                "assign", [str(idx + 1)], response, "success", None
                            )
                        except Exception:
                            logger.exception("Failed to complete assignment")
                            if self._client:
                                await self._client.reply_text(frame, "❌ 指派失败，请稍后重试或联系管理员。")
                        finally:
                            del self._pending_assignments[wechat_user_id]
                        return
                    else:
                        if self._client:
                            await self._client.reply_text(frame, f"❌ 无效序号，请输入 1-{len(issues)}")
                        return

            # 2.6. Check for pending wiki selection numeric reply
            if wechat_user_id in self._pending_wiki:
                text = msg_ctx.text.strip()
                if text.isdigit():
                    page_ids = self._pending_wiki[wechat_user_id]
                    idx = int(text) - 1 if text.isascii() and len(text) <= 3 else -1
                    if 0 <= idx < len(page_ids):
                        from app.services import wiki_service
                        # Unbound readers (user_id=None) can still open public pages.
                        page = await wiki_service.get_page_for_user(
                            db, page_ids[idx], bot_user.flowy_user_id if bot_user else None
                        )
                        if page:
                            # Convert local file paths to public URLs
                            import re as _re

                            from app.utils.settings import get_frontend_url
                            try:
                                public_url = await get_frontend_url(db)
                            except Exception:
                                public_url = ""
                            content = page.content or "_暂无内容_"
                            if public_url:
                                content = _re.sub(
                                    r'\(/api/v1/wiki/files/',
                                    f'({public_url}/api/v1/wiki/files/',
                                    content,
                                )
                            handlers = CommandHandlers(db, bot_user, wechat_user_id, client=self._client, frame=frame)
                            response = await handlers._temporary_detail(
                                page.title, content, page.summary or None, kind="wiki"
                            )
                            if self._client:
                                await self._client.reply_markdown(frame, response)
                            await self._log_command(
                                db, wechat_user_id, bot_user.flowy_user_id if bot_user else None,
                                "wiki", [str(idx + 1)], response, "success", None
                            )
                        else:
                            if self._client:
                                await self._client.reply_text(frame, "❌ 该页面不存在或没有访问权限")
                        del self._pending_wiki[wechat_user_id]
                        return
                    else:
                        if self._client:
                            await self._client.reply_text(frame, f"❌ 无效序号，请输入 1-{len(page_ids)}")
                        return

            # 2.7. Resend a quoted bot result (e.g. "再发一次，文件损坏").
            # WeChat only includes quoted text, so re-run the original search
            # where possible to produce fresh download links.
            if (
                not msg_ctx.text.strip().startswith("/")
                and is_resend_request(msg_ctx.text)
                and looks_like_bot_output(msg_ctx.quoted_content)
            ):
                await self._resend_quoted(db, frame, msg_ctx, bot_user)
                return

            # 3. Parse command
            parsed = await cmd_parser.parse(msg_ctx)

            if not parsed:
                # No command matched. Stay silent when the message @-mentions the
                # bot together with other people — it is likely directed at the
                # others, so replying with a help hint would just be noise.
                if self._should_stay_silent(msg_ctx):
                    logger.debug(
                        "Message @-mentions the bot and others with no matching command; staying silent"
                    )
                    return
                # Otherwise send a help hint
                if self._client and msg_ctx.text.strip():
                    await self._client.reply_text(
                        frame,
                        "💡 发送 /help 查看可用指令\n或 @我 并输入指令来操作 Flowy",
                    )
                return

            command_name = parsed.command
            cmd_def = COMMANDS.get(command_name, {})

            # 4. Check if user is registered (bind is exempt)
            if not bot_user and not cmd_def.get("allow_unregistered"):
                if self._client:
                    await self._client.reply_text(
                        frame,
                        "️ 您还没有权限使用此机器人，请联系管理员添加。\n"
                        "或使用管理员生成的绑定指令: `/bind <token>`",
                    )
                await self._log_command(
                    db, wechat_user_id, None, command_name, parsed.args,
                    "⚠️ 无权限", "failed", "User not registered"
                )
                return

            # 5. Check permission (bind is exempt)
            if bot_user and not check_permission(bot_user.role, command_name):
                if self._client:
                    await self._client.reply_text(
                        frame, f"⚠️ 您的角色 ({bot_user.role}) 没有权限执行 /{command_name}"
                    )
                await self._log_command(
                    db, wechat_user_id, bot_user.flowy_user_id, command_name, parsed.args,
                    "⚠️ 权限不足", "failed", "Insufficient permissions"
                )
                return

            # 6. Execute handler
            # A new command supersedes the previous numbered prompt.
            self._pending_assignments.pop(wechat_user_id, None)
            self._pending_wiki.pop(wechat_user_id, None)
            handlers = CommandHandlers(db, bot_user, wechat_user_id, client=self._client, frame=frame)
            handler_name = cmd_def.get("handler", "")
            handler_func = getattr(handlers, handler_name, None)

            if not handler_func:
                if self._client:
                    await self._client.reply_text(frame, f"❌ 指令处理器不存在: {handler_name}")
                return

            # Extract @mentions from incoming message
            mentioned = self._extract_mentions(frame)

            # Attach bot client to frame for handlers that need it (e.g., image download)
            frame["_bot_client"] = self._client

            try:
                response = await handler_func(parsed.args, parsed.quote_context, frame)

                # Transfer pending wiki results from handler to service
                if handlers.pending_wiki_results:
                    self._pending_wiki[wechat_user_id] = handlers.pending_wiki_results

                if self._client:
                    # Split long messages for WeChat Work limit
                    for chunk in split_for_wecom(response):
                        await self._client.reply_markdown(frame, chunk, mentioned)
                await self._log_command(
                    db, wechat_user_id, bot_user.flowy_user_id if bot_user else None, command_name,
                    parsed.args, response, "success", None
                )
            except Exception as e:
                logger.exception(f"Handler error for /{command_name}")
                error_msg = "❌ 执行出错，请稍后重试或联系管理员。"
                if self._client:
                    await self._client.reply_text(frame, error_msg, mentioned)
                await self._log_command(
                    db, wechat_user_id, bot_user.flowy_user_id if bot_user else None, command_name,
                    parsed.args, error_msg, "failed", str(e)
                )

    def _should_stay_silent(self, msg_ctx) -> bool:
        """Return True when the bot should stay silent on an unmatched message.

        In group chats, if a message @-mentions the bot *and* other people but
        no command was matched, the message is likely aimed at the other people
        (e.g. "@assistant @alice 帮忙处理一下"), so replying with a help hint
        would be noise. A bare acknowledgement ("收到", "好的") also needs no
        reply even when the bot was @-mentioned by accident.
        """
        if is_acknowledgement(msg_ctx.text):
            return True
        if msg_ctx.chattype != "group":
            return False
        mentioned = msg_ctx.mentioned_list
        if not mentioned:
            return False
        bot_userid = self._bot_id
        if not bot_userid:
            return False
        mentioned_ids = {str(m) for m in mentioned}
        bot_mentioned = bot_userid in mentioned_ids
        others_mentioned = any(m != bot_userid for m in mentioned_ids)
        return bot_mentioned and others_mentioned

    async def _resend_quoted(self, db: AsyncSession, frame: dict, msg_ctx, bot_user) -> None:
        """Re-send a quoted bot result, regenerating links when possible."""
        quoted = (msg_ctx.quoted_content or "").strip()
        if not quoted:
            return

        # File search results: re-run the search so download tokens are fresh.
        file_match = re.search(r"匹配[「\"]([^」\"\n]+)[」\"]", quoted)
        if file_match:
            if not bot_user or not check_permission(bot_user.role, "file"):
                if self._client:
                    await self._client.reply_text(
                        frame, "⚠️ 当前账号没有权限重新发送文件搜索结果，请先绑定或联系管理员。"
                    )
                return
            keywords = [part.strip() for part in file_match.group(1).split(" / ") if part.strip()]
            handlers = CommandHandlers(
                db, bot_user, msg_ctx.from_userid, client=self._client, frame=frame
            )
            frame["_bot_client"] = self._client
            try:
                response = await handlers.handle_file(keywords, {}, frame)
                status, error = "success", None
            except Exception as exc:
                logger.exception("Failed to resend quoted file results")
                response = "❌ 重新发送失败，请稍后重试或联系管理员。"
                status, error = "failed", str(exc)
            if self._client:
                for chunk in split_for_wecom(response):
                    await self._client.reply_markdown(frame, chunk)
            await self._log_command(
                db, msg_ctx.from_userid, bot_user.flowy_user_id,
                "file", keywords, response, status, error,
            )
            return

        # Temporary detail links: clone the stored detail with a fresh token.
        link_match = re.search(r"\[点击查看详情\]\(([^)\s]+)\)", quoted)
        if link_match:
            from app.services.temporary_bot_detail_service import TemporaryBotDetailService
            from app.utils.settings import get_frontend_url

            token = link_match.group(1).rstrip("/").split("/")[-1]
            detail_service = TemporaryBotDetailService()
            stored = await detail_service.get_active(db, token)
            if stored:
                _, raw_token = await detail_service.create(
                    db,
                    bot_user.flowy_user_id if bot_user else None,
                    stored.title,
                    stored.summary,
                    stored.content,
                    kind=stored.kind,
                )
                try:
                    base = (await get_frontend_url(db)).rstrip("/")
                except Exception:
                    base = ""
                url = f"{base}/#/public/bot-details/{raw_token}" if base else f"/public/bot-details/{raw_token}"
                response = f"**{stored.title}**\n\n{stored.summary}\n\n[点击查看详情]({url})"
            else:
                response = "❌ 原内容链接已失效，请重新发送查询指令。"
            if self._client:
                for chunk in split_for_wecom(response):
                    await self._client.reply_markdown(frame, chunk)
            await self._log_command(
                db, msg_ctx.from_userid, bot_user.flowy_user_id if bot_user else None,
                "resend", [], response, "success", None,
            )
            return

        # Fallback: echo the quoted bot content (e.g. /soft download links).
        if self._client:
            for chunk in split_for_wecom(quoted):
                await self._client.reply_markdown(frame, chunk)
        await self._log_command(
            db, msg_ctx.from_userid, bot_user.flowy_user_id if bot_user else None,
            "resend", [], quoted, "success", None,
        )

    def _extract_mentions(self, frame: dict) -> list[str]:
        """Extract @mentioned userids from incoming message frame."""
        body = frame.get("body", {})
        mentioned: list[str] = []
        # SDK may include mentioned_list in the message
        if "mentioned_list" in body:
            ml = body["mentioned_list"]
            if isinstance(ml, list):
                mentioned.extend(str(m) for m in ml)
        return mentioned

    async def _get_bot_user(
        self, db: AsyncSession, wechat_user_id: str
    ) -> WeChatWorkBotUser | None:
        query = select(WeChatWorkBotUser).where(
            WeChatWorkBotUser.wechat_user_id == wechat_user_id
        )
        result = await db.execute(query)
        bot_user = result.scalar_one_or_none()
        if bot_user and bot_user.flowy_user_id:
            from app.models.user import User

            user = await db.get(User, bot_user.flowy_user_id)
            if not user or not user.is_active:
                return None
        return bot_user

    async def _log_command(
        self,
        db: AsyncSession,
        wechat_user_id: str,
        flowy_user_id: str | None,
        command: str,
        args: list[str],
        response: str,
        status: str,
        error: str | None,
    ) -> None:
        log_entry = WeChatWorkBotLog(
            id=str(uuid.uuid4()),
            wechat_user_id=wechat_user_id,
            flowy_user_id=flowy_user_id,
            command=command,
            args=json.dumps(args, ensure_ascii=False),
            response=response[:2000],  # truncate long responses
            status=status,
            error=error,
            created_at=datetime.now().isoformat(),
        )
        db.add(log_entry)
        try:
            await db.commit()
        except Exception:
            logger.exception("Failed to log bot command")
            await db.rollback()

    async def load_config_and_start(self) -> bool:
        """Load config from DB and start the bot if configured. Returns True if started."""
        async with async_session() as db:
            config = await db.get(WeChatWorkBotConfig, "config")
            if not config:
                logger.info("No bot config found in database")
                return False

            cfg = config.config_dict
            bot_id = cfg.get("bot_id", "")
            secret_encrypted = cfg.get("secret", "")

            if not bot_id or not secret_encrypted:
                logger.info(f"Bot config incomplete: bot_id={bool(bot_id)}, secret={bool(secret_encrypted)}")
                return False

            try:
                secret = decrypt_token(secret_encrypted)
            except Exception as e:
                logger.error(f"Failed to decrypt bot secret: {e}")
                return False

            ai_enabled = cfg.get("ai_enabled", False)
            ai_config = None
            if ai_enabled:
                ai_api_key_encrypted = cfg.get("ai_api_key", "")
                ai_api_key = ""
                if ai_api_key_encrypted:
                    try:
                        ai_api_key = decrypt_token(ai_api_key_encrypted)
                    except Exception as e:
                        logger.error(f"Failed to decrypt AI API key: {e}")
                ai_config = {
                    "ai_base_url": cfg.get("ai_base_url", "https://api.openai.com/v1"),
                    "ai_api_key": ai_api_key,
                    "ai_model": cfg.get("ai_model", "gpt-4o-mini"),
                }
                logger.info(f"AI enabled: model={ai_config['ai_model']}, base_url={ai_config['ai_base_url']}")

            try:
                await self.start(bot_id, secret, ai_enabled, ai_config)
                return True
            except Exception as e:
                logger.error(f"Failed to start bot from config: {e}")
                return False


# Global singleton
bot_service = WeChatWorkBotService()
