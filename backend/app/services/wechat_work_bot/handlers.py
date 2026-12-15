"""Command handlers for WeChat Work bot."""

import io
import json
import logging
import re
import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.issue import (
    Comment,
    Issue,
    Label,
    issue_assignees,
    issue_labels_table,
    issue_milestones_table,
)
from app.models.tracking import Milestone
from app.models.user import User
from app.models.wechat_work_bot import WeChatWorkBotUser
from app.services.wechat_work_bot.attachment_names import (
    encode_attachment_name,
    normalize_attachment_name,
)
from app.services.wechat_work_bot.bind_token import verify_bind_token

logger = logging.getLogger("uvicorn")


def _format_file_size(size: int | None) -> str:
    if size is None or size < 0:
        return "未知"
    value = float(size)
    units = ("B", "KB", "MB", "GB", "TB")
    unit = units[0]
    for candidate in units:
        unit = candidate
        if value < 1024 or candidate == units[-1]:
            break
        value /= 1024
    if unit == "B":
        return f"{int(value)} B"
    rendered = f"{value:.1f}".rstrip("0").rstrip(".")
    return f"{rendered} {unit}"


def _parse_search_terms(text: str) -> list[str]:
    """Split a search string into terms, respecting quoted phrases.

    Unlike shlex, backslashes are kept verbatim so regex patterns like ``\\.pdf$``
    survive intact. Quotes only serve to group words containing spaces.

    Examples::

        >>> _parse_search_terms('foo bar')
        ['foo', 'bar']
        >>> _parse_search_terms('"service tmri" pdf')
        ['service tmri', 'pdf']
        >>> _parse_search_terms(r'\\.pdf$')
        ['\\\\.pdf$']
    """
    terms: list[str] = []
    current: list[str] = []
    in_quotes = False
    for char in text:
        if char == '"':
            in_quotes = not in_quotes
        elif char in (" ", "\t") and not in_quotes:
            if current:
                terms.append("".join(current))
                current = []
        else:
            current.append(char)
    if current:
        terms.append("".join(current))
    return terms


class CommandHandlers:
    """Handles all bot commands. Each handler returns a markdown string."""

    def __init__(
        self,
        db: AsyncSession,
        bot_user: WeChatWorkBotUser | None = None,
        wechat_user_id: str = "",
        client: object | None = None,
        frame: dict | None = None,
    ):
        self.db = db
        self.bot_user = bot_user
        self.wechat_user_id = wechat_user_id
        self.client = client
        self.frame = frame
        # Set by handlers to pass pending selection data back to service
        self.pending_wiki_results: list[str] | None = None

    async def _temporary_detail(
        self,
        title: str,
        content: str,
        summary: str | None = None,
        kind: str = "generic",
    ) -> str:
        """Store long read-only output and return a compact WeChat markdown reply."""
        from app.services.temporary_bot_detail_service import TemporaryBotDetailService
        from app.utils.settings import get_frontend_url

        clean = re.sub(r"[`*_>#|\[\]()]+", " ", content)
        clean = re.sub(r"\s+", " ", clean).strip()
        short = (summary or clean or "暂无概括").strip()
        if len(short) > 140:
            short = short[:137].rstrip() + "..."
        creator_id = self.bot_user.flowy_user_id if self.bot_user else None
        _, token = await TemporaryBotDetailService().create(
            self.db, creator_id, title[:500], short, content, kind=kind
        )
        try:
            base = (await get_frontend_url(self.db)).rstrip("/")
        except Exception:
            base = ""
        url = f"{base}/#/public/bot-details/{token}" if base else f"/public/bot-details/{token}"
        return f"**{title}**\n\n{short}\n\n[点击查看详情]({url})"

    # ─── General ──────────────────────────────────────────────

    @staticmethod
    def _normalize_quoted_text(text: str) -> str:
        """Convert plain-text newlines to Markdown paragraph breaks.

        WeChat Work quoted messages are typically plain text with single \\n.
        If the text doesn't contain Markdown syntax, convert \\n → \\n\\n so
        it renders as proper paragraphs.
        """
        if not text:
            return text

        # Quick markers that suggest the text is already Markdown.
        _md_patterns = (
            r"**",
            r"__",  # bold
            r"* ",
            r"- ",  # unordered list
            r"# ",
            r"## ",  # headings
            r"[",  # links / images
            r"|",  # tables
            r"```",  # code fences
            r"> ",  # block quotes
        )
        if any(p in text for p in _md_patterns):
            return text

        # Plain text: double up single newlines for Markdown paragraphs.
        import re

        # Normalize: collapse 3+ newlines, then double single newlines.
        text = re.sub(r"\n{3,}", "\n\n", text)
        text = text.replace("\n", "\n\n")
        return text

    async def _get_assigned_issue_ids(self) -> list[str] | None:
        """Get issue IDs assigned to the current user.

        Returns None if user info is not available (show all issues).
        Returns empty list if no issues are assigned.
        """
        if not self.bot_user:
            return None  # Unregistered user, show all

        flowy_user_id = self.bot_user.flowy_user_id
        wechat_user_id = self.wechat_user_id

        # Query issue_assignees for this user
        conditions = []
        if flowy_user_id:
            conditions.append(issue_assignees.c.user_id == flowy_user_id)
        if wechat_user_id:
            conditions.append(issue_assignees.c.wechat_user_id == wechat_user_id)

        if not conditions:
            return None

        from sqlalchemy import or_

        query = select(issue_assignees.c.issue_id).where(or_(*conditions))
        result = await self.db.execute(query)
        return [row[0] for row in result.all()]

    async def _resolve_issue(self, query_text: str) -> "Issue | str":
        """Resolve an issue by ID prefix or title fuzzy match.

        Returns the Issue object on success, or an error message string:
        - "not_found": no match at all
        - A formatted string when multiple title matches exist
        """
        if not query_text.strip():
            return "not_found"
        # Try ID prefix match first
        result = await self.db.execute(
            select(Issue).where(Issue.id.startswith(query_text, autoescape=True)).limit(10)
        )
        issues = result.scalars().all()

        # Try title fuzzy match
        if not issues:
            result = await self.db.execute(
                select(Issue)
                .where(Issue.title.like(f"%{query_text}%"))
                .order_by(Issue.updated_at.desc())
                .limit(10)
            )
            issues = result.scalars().all()
        if len(issues) == 1:
            return issues[0]
        elif len(issues) > 1:
            lines = ["🔍 找到多个匹配的问题 (请更精确地指定):\n"]
            for i in issues[:5]:
                lines.append(f"- #{i.id[:8]} {i.title}")
            if len(issues) > 5:
                lines.append(f"- _...还有 {len(issues) - 5} 条_")
            return "\n".join(lines)
        return "not_found"

    async def handle_help(self, args: list[str], quote: dict, frame: dict = None) -> str:
        chattype = quote.get("chattype", "single")
        chat_hint = "💬 群聊模式" if chattype == "group" else "💬 私聊模式"

        return rf"""##  Flowy 机器人指令
> {chat_hint}

### 🔍 查询类
| 指令 | 说明 |
| --- | --- |
| `/list` `/列表` [status] | 问题列表 |
| `/view` `/查看` <编号或标题> | 查看问题/需求详情 |
| `/stats` `/统计` | 问题统计 |
| `/test` `/测试` <编号> | 查询测试申请状态和报告 |
| `/wiki` `/知识库` [关键词] | 搜索知识库（公开页面无需绑定账号） |
| `/file` `/文件` [关键词] | 搜索内网文件 |
| `/soft` `/软件` [组件标识] [/all] | 软件版本说明与下载；`/all`（或 `--all`）查看全部历史版本 |

### ✏️ 操作类
| 指令 | 说明 |
| --- | --- |
| `/create` `/创建` [类型] <标题> [描述] | 创建问题/需求 |
| `/collect` `/采集` [分钟] | 发起问题或需求采集（默认 24 小时） |
| `/update` `/修改` <id> <字段> <值> | 更新问题 |
| `/close` `/关闭` <id> [原因] | 关闭问题 |
| `/resolve` `/解决` <id> [说明] | 解决问题 |
| `/assign` `/指派` <id> <用户名> | 指派问题 |
| `/priority` `/优先级` <id> <级别> | 调整优先级 |
| `/comment` `/评论` <id> [内容] | 评论问题；`追加 <内容>` 写入描述 |
| `/wiki add` `<标题> \| <内容>` | 快速添加知识库页面 |

### 🎯 里程碑
| 指令 | 说明 |
| --- | --- |
| `/milestone` `/里程碑` <操作> | 里程碑管理 |

### 👥 人员管理 (管理员)
| 指令 | 说明 |
| --- | --- |
| `/add_user` `/添加用户` <id> [角色] | 添加用户 |
| `/remove_user` `/移除用户` <id> | 移除用户 |
| `/set_role` `/设置角色` <id> <角色> | 设置角色 |
| `/list_users` `/用户列表` | 列出用户 |

### 🔗 账号绑定
| 指令 | 说明 |
| --- | --- |
| `/bind` `/绑定` <token> | 绑定 Flowy 账号 |

### 💡 使用提示
- 引用消息后发送指令，自动提取内容
- `/assign @某人` 可快速指派
- 优先级支持：紧急/高/中/低
"""

    async def handle_list(self, args: list[str], quote: dict, frame: dict = None) -> str:
        from datetime import datetime as dt
        from datetime import timedelta

        show_all = args and args[0].lower() == "all"
        assigned_issue_ids = await self._get_assigned_issue_ids()
        assigned_set = set(assigned_issue_ids) if assigned_issue_ids else set()

        # Time filter: only show resolved/closed issues from last 30 days
        # open/in_progress issues are not time-limited
        days_limit = 30
        cutoff_date = (dt.now() - timedelta(days=days_limit)).isoformat()

        base_filter = Issue.status != "cancelled"
        if not show_all:
            # Include open/in_progress (no time limit) + recent resolved/closed
            time_filter = (Issue.status.in_(["open", "proposed", "in_progress", "accepted"])) | (
                Issue.updated_at >= cutoff_date
            )
            base_filter = base_filter & time_filter

        query = select(Issue).where(base_filter)
        query = query.order_by(Issue.created_at.desc()).limit(50)
        result = await self.db.execute(query)
        all_issues = result.scalars().all()

        if not all_issues:
            return " 没有找到匹配的问题"

        assigned_set_local = assigned_set

        status_text = {
            "open": "[待处理]",
            "proposed": "[提议]",
            "in_progress": "[进行中]",
            "accepted": "[已接受]",
            "resolved": "[已解决]",
            "closed": "[已关闭]",
            "cancelled": "[已取消]",
            "rejected": "[已拒绝]",
        }
        priority_text = {
            "critical": "🔴紧急",
            "high": "🟠高",
            "medium": "中",
            "low": "低",
            "trivial": "⚪无关紧要",
        }

        def _resolve_end(issue) -> dt:
            """Return the time to measure against: closed_at for resolved/closed, now otherwise."""
            if issue.status in ("resolved", "closed") and issue.closed_at:
                try:
                    return dt.fromisoformat(issue.closed_at[:19])
                except (ValueError, TypeError):
                    pass
            return dt.now()

        def format_row(issue, is_mine: bool = False):
            end = _resolve_end(issue)
            created = dt.fromisoformat(issue.created_at[:19])
            seconds = int((end - created).total_seconds())
            if seconds < 60:
                duration = f"{seconds}秒"
            elif seconds < 3600:
                duration = f"{seconds // 60}分"
            elif seconds < 86400:
                duration = f"{seconds // 3600}时"
            else:
                duration = f"{seconds // 86400}天"
            st = status_text.get(issue.status, f"[{issue.status}]")
            pt = priority_text.get(issue.priority, issue.priority)
            title = issue.title[:25] + ".." if len(issue.title) > 25 else issue.title
            prefix = "★ " if is_mine else ""
            return f"| {st} | #{issue.id[:8]} | {prefix}{title} | {pt} | {duration} |"

        # Group by status in desired order:
        # 待处理 → 进行中 → 待审核 → 已解决 → 已关闭 → (终态)
        groups = [
            ("🔴 待处理", ["open"]),
            ("🔵 进行中", ["in_progress"]),
            ("🟡 待审核", ["proposed", "accepted"]),
            ("✅ 已解决", ["resolved"]),
            ("⬛ 已关闭", ["closed"]),
            ("⚪ 已结束", ["cancelled", "rejected"]),
        ]

        header = "| 状态 | ID | 标题 | 优先级 | 耗时 |"
        sep = "| --- | --- | --- | --- | --- |"
        lines: list[str] = []

        for group_label, group_statuses in groups:
            group_issues = [i for i in all_issues if i.status in group_statuses]
            if not group_issues:
                continue

            # Within group: my issues first, then others
            my_in_group = [i for i in group_issues if i.id in assigned_set_local]
            other_in_group = [i for i in group_issues if i.id not in assigned_set_local]

            lines.append(f"### {group_label} ({len(group_issues)})")
            lines.append(header)
            lines.append(sep)
            for issue in my_in_group:
                lines.append(format_row(issue, is_mine=True))
            for issue in other_in_group:
                lines.append(format_row(issue, is_mine=False))
            lines.append("")

        if not lines:
            return " 没有找到匹配的问题"

        scope = "全部" if show_all else f"近{days_limit}天"
        if len(all_issues) == 50:
            lines.append(f"> _仅显示最近 50 条 · {scope}_")

        response = "\n".join(lines).rstrip()
        status_labels = {
            "open": "待处理",
            "in_progress": "进行中",
            "proposed": "待审核",
            "accepted": "已接受",
            "resolved": "已解决",
            "closed": "已关闭",
            "cancelled": "已取消",
            "rejected": "已拒绝",
        }
        priority_labels = {
            "critical": "紧急",
            "high": "高",
            "medium": "中",
            "low": "低",
            "trivial": "无关紧要",
        }
        type_labels = {"bug": "问题", "feature": "需求"}
        status_counts: dict[str, int] = {}
        priority_counts: dict[str, int] = {}
        type_counts: dict[str, int] = {}
        dashboard_issues: list[dict[str, object]] = []
        # Charts cover every match; only the message and detail rows are capped.
        totals = await self.db.execute(
            select(Issue.status, Issue.priority, Issue.issue_type, func.count(Issue.id))
            .where(base_filter)
            .group_by(Issue.status, Issue.priority, Issue.issue_type)
        )
        for status, priority, issue_type, count in totals.all():
            status_counts[status] = status_counts.get(status, 0) + count
            priority_counts[priority] = priority_counts.get(priority, 0) + count
            issue_type = issue_type or "bug"
            type_counts[issue_type] = type_counts.get(issue_type, 0) + count
        total = sum(status_counts.values())
        today = dt.now().date()
        activity_start = (today - timedelta(days=29)).isoformat()
        created_day = func.substr(Issue.created_at, 1, 10)
        activity_rows = await self.db.execute(
            select(created_day, func.count(Issue.id))
            .where(base_filter, created_day >= activity_start, created_day <= today.isoformat())
            .group_by(created_day)
        )
        activity_counts = dict(activity_rows.all())
        for issue in all_issues:
            issue_type = issue.issue_type or "bug"
            created = dt.fromisoformat(issue.created_at[:19])
            end = _resolve_end(issue)
            dashboard_issues.append(
                {
                    "title": issue.title,
                    "status": issue.status,
                    "priority": issue.priority,
                    "issue_type": issue_type,
                    "created_at": issue.created_at,
                    "updated_at": issue.updated_at,
                    "duration_seconds": max(0, int((end - created).total_seconds())),
                }
            )
        activity = [
            {
                "date": (today - timedelta(days=offset)).isoformat(),
                "count": activity_counts.get((today - timedelta(days=offset)).isoformat(), 0),
            }
            for offset in range(29, -1, -1)
        ]
        dashboard = {
            "kind": "issue-list",
            "scope": scope,
            "total": total,
            "shown": len(dashboard_issues),
            "statuses": [
                {"key": key, "label": status_labels.get(key, key), "count": count}
                for key, count in status_counts.items()
            ],
            "priorities": [
                {"key": key, "label": priority_labels.get(key, key), "count": count}
                for key, count in priority_counts.items()
            ],
            "types": [
                {"key": key, "label": type_labels.get(key, key), "count": count}
                for key, count in type_counts.items()
            ],
            "activity": activity,
            "issues": dashboard_issues,
        }
        marker = f"<!-- flowy-dashboard:{json.dumps(dashboard, ensure_ascii=False)} -->"
        detail_content = f"{marker}\n\n{response}"
        detail_reply = await self._temporary_detail(
            "问题列表", detail_content, f"共 {total} 个问题，范围：{scope}"
        )
        overview = response
        if len(overview) > 1800:
            overview = (
                overview[:1800].rsplit("\n", 1)[0].rstrip() + "\n\n> 其余问题和图表请点击详情查看"
            )
        return f"{overview}\n\n{detail_reply}"

    async def handle_view(self, args: list[str], quote: dict, frame: dict = None) -> str:
        """Show one bug/requirement through a temporary read-only detail link."""
        if not args:
            return "❌ 用法: `/view <编号或标题>`\n\n例：`/view #a1b2c3d4` 或 `/查看 登录报错`"
        query = " ".join(args).removeprefix("#").strip()
        resolved = await self._resolve_issue(query)
        if isinstance(resolved, str):
            return f"❌ 找不到问题: {query}" if resolved == "not_found" else resolved
        issue = resolved
        type_name = "需求" if issue.issue_type == "feature" else "Bug"
        status_names = {
            "open": "待处理",
            "proposed": "提议",
            "in_progress": "进行中",
            "accepted": "已接受",
            "resolved": "已解决",
            "closed": "已关闭",
            "cancelled": "已取消",
            "rejected": "已拒绝",
        }
        priority_names = {
            "critical": "紧急",
            "high": "高",
            "medium": "中",
            "low": "低",
            "trivial": "低",
        }
        content = "\n".join(
            [
                f"## {type_name} #{issue.id[:8]}",
                f"- 状态：{status_names.get(issue.status, issue.status)}",
                f"- 优先级：{priority_names.get(issue.priority, issue.priority)}",
                f"- 报告人：{issue.reporter.display_name if issue.reporter else '未知'}",
                f"- 创建时间：{issue.created_at[:19]}",
                "",
                "## 描述",
                issue.description or "暂无描述",
            ]
        )
        comments_result = await self.db.execute(
            select(Comment)
            .where(Comment.issue_id == issue.id, Comment.status == "valid")
            .order_by(Comment.created_at)
        )
        comments = comments_result.scalars().all()
        if comments:
            content += "\n\n## 评论\n\n" + "\n\n".join(
                f"**{c.author.display_name if c.author else '未知'}** · {c.created_at[:19]}\n\n{c.body}"
                for c in comments
            )
        return await self._temporary_detail(
            issue.title,
            content,
            f"{type_name} · {status_names.get(issue.status, issue.status)} · {issue.title}",
        )

    async def handle_stats(self, args: list[str], quote: dict, frame: dict = None) -> str:
        from datetime import datetime as dt
        from datetime import timedelta

        show_all = args and args[0].lower() == "all"
        assigned_issue_ids = await self._get_assigned_issue_ids()

        # Time filter: only count resolved/closed issues from last 30 days
        # open/in_progress issues are not time-limited
        days_limit = 30
        cutoff_date = (dt.now() - timedelta(days=days_limit)).isoformat()

        base_filter = Issue.status != "cancelled"
        if not show_all:
            # For non-all view: include open/in_progress (no time limit) + recent resolved/closed
            time_filter = (Issue.status.in_(["open", "proposed", "in_progress", "accepted"])) | (
                Issue.updated_at >= cutoff_date
            )
            base_filter = base_filter & time_filter

        if assigned_issue_ids is not None:
            if assigned_issue_ids:
                filter_cond = Issue.id.in_(assigned_issue_ids)
                base_filter = base_filter & filter_cond
            else:
                return " 没有指派给你的问题"

        total_q = select(func.count(Issue.id)).where(base_filter)
        total = (await self.db.execute(total_q)).scalar() or 0

        status_q = (
            select(Issue.status, func.count(Issue.id)).where(base_filter).group_by(Issue.status)
        )
        status_counts = dict((await self.db.execute(status_q)).all())

        priority_q = (
            select(Issue.priority, func.count(Issue.id)).where(base_filter).group_by(Issue.priority)
        )
        priority_counts = dict((await self.db.execute(priority_q)).all())

        # Find longest running active tasks
        active_filter = base_filter & Issue.status.in_(
            ["open", "proposed", "in_progress", "accepted"]
        )
        longest_q = select(Issue).where(active_filter).order_by(Issue.created_at.asc()).limit(3)
        longest_issues = (await self.db.execute(longest_q)).scalars().all()

        status_text = {
            "open": "待处理",
            "proposed": "提议",
            "in_progress": "进行中",
            "accepted": "已接受",
            "resolved": "已解决",
            "closed": "已关闭",
        }
        priority_text = {
            "critical": "紧急",
            "high": "高",
            "medium": "中",
            "low": "低",
            "trivial": "无关紧要",
        }

        now_str = dt.now().strftime("%H:%M")
        scope = f"近{days_limit}天" if not show_all else "全部"

        lines = [
            "### 📊 问题统计",
            f"> {now_str} · {scope} · 共 **{total}** 个",
            "",
            "**按状态:**",
            "| 状态 | 数量 | 占比 |",
            "| --- | ---: | ---: |",
        ]

        for status, count in sorted(status_counts.items(), key=lambda x: -x[1]):
            label = status_text.get(status, status)
            pct = int(count / max(total, 1) * 100)
            lines.append(f"| {label} | `{count}` | {pct}% |")

        # Overall progress bar (resolved + closed vs total)
        resolved_count = status_counts.get("resolved", 0) + status_counts.get("closed", 0)
        progress_pct = int(resolved_count / max(total, 1) * 100)
        progress_bar = "■" * min(progress_pct // 10, 10) + "□" * (10 - min(progress_pct // 10, 10))
        lines.extend(
            [
                "",
                "**📈 当前进度:**",
                f"{progress_bar} {progress_pct}%（已解决 {resolved_count} / 总计 {total}）",
            ]
        )

        lines.extend(
            [
                "",
                "**按优先级:**",
                "| 优先级 | 数量 |",
                "| --- | ---: |",
            ]
        )

        for priority, count in sorted(priority_counts.items(), key=lambda x: -x[1]):
            label = priority_text.get(priority, priority)
            lines.append(f"| {label} | `{count}` |")

        # Add longest running tasks section
        if longest_issues:
            lines.extend(
                [
                    "",
                    "**⏱ 最长耗时任务:**",
                ]
            )
            for issue in longest_issues:
                now = dt.now()
                created = dt.fromisoformat(issue.created_at[:19])
                days = (now - created).days
                hours = int((now - created).total_seconds() / 3600)
                duration = f"{days}天" if days > 0 else f"{hours}时"
                title = issue.title[:20] + ".." if len(issue.title) > 20 else issue.title
                lines.append(f"- #{issue.id[:8]} {title} — {duration}")

        response = "\n".join(lines)
        if len(response) > 1200:
            return await self._temporary_detail("问题统计", response, f"{scope}共 {total} 个问题")
        return response

    # ─── Issue Management ─────────────────────────────────────

    async def handle_collect(self, args: list[str], quote: dict, frame: dict = None) -> str:
        """Generate a one-time public issue request link for a bound bot member."""
        if not self.bot_user or not self.bot_user.flowy_user_id:
            return "⚠️ 发起采集需要绑定 Flowy 账号，请先联系管理员绑定"
        expires_in_minutes = 1440
        if args:
            if len(args) != 1 or not args[0].isdigit():
                return "❌ 用法: `/collect [有效期分钟]`（5～10080，默认 1440）"
            expires_in_minutes = int(args[0])
        from app.services.temporary_issue_link_service import TemporaryIssueLinkService
        from app.utils.settings import get_frontend_url

        try:
            link, raw_token = await TemporaryIssueLinkService().create(
                self.db, self.bot_user.flowy_user_id, expires_in_minutes
            )
            frontend_url = await get_frontend_url(self.db)
        except ValueError as exc:
            return f"❌ 无法发起采集：{exc}"
        except Exception:
            logger.exception("Failed to generate temporary issue link")
            return "❌ 发起采集失败，请稍后重试"
        url = f"{frontend_url}/#/public/issue-links/{raw_token}"
        expires_at = datetime.fromisoformat(link.expires_at).astimezone()
        expires_text = expires_at.strftime("%Y-%m-%d %H:%M")
        return (
            "✅ **问题或需求采集**\n\n"
            f"[提交问题或需求]({url})\n\n"
            f"- 有效期：{expires_in_minutes} 分钟\n"
            f"- 到期时间：{expires_text}\n"
            "- 提交后立即失效"
        )

    async def handle_create(self, args: list[str], quote: dict, frame: dict = None) -> str:
        if not args:
            return "❌ 用法: `/create [类型] <标题> [描述...]`\n\n类型: bug/问题/缺陷 | feature/需求/功能/特性（默认 bug）\n标题后的内容自动作为描述，引用消息内容也会合并到描述"

        # Creating issues requires a linked Flowy account
        if not self.bot_user or not self.bot_user.flowy_user_id:
            return "⚠️ 创建问题需要绑定 Flowy 账号，请先联系管理员绑定"

        # Type mapping (English + Chinese)
        type_map: dict[str, str] = {
            "bug": "bug",
            "问题": "bug",
            "缺陷": "bug",
            "feature": "feature",
            "需求": "feature",
            "功能": "feature",
            "特性": "feature",
        }
        issue_type = "bug"
        if args[0].lower() in type_map:
            issue_type = type_map[args[0].lower()]
            args = args[1:]

        if not args:
            return "❌ 用法: `/create [类型] <标题> [描述...]`"

        # First non-type arg is the title, rest is description
        title = args[0]
        desc_parts: list[str] = []
        if len(args) > 1:
            desc_parts.append(" ".join(args[1:]))
        # Command multi-line text and quoted content both belong in the description.
        for extra_description in (
            quote.get("multiline_body", ""),
            quote.get("quoted_content", ""),
        ):
            normalized = self._normalize_quoted_text(extra_description)
            if normalized:
                desc_parts.append(normalized)
        description = "\n\n".join(desc_parts)

        now = datetime.now().isoformat()
        issue = Issue(
            id=str(uuid.uuid4()),
            title=title,
            description=description,
            issue_type=issue_type,
            status="open",
            priority="medium",
            reporter_id=self.bot_user.flowy_user_id,
            created_at=now,
            updated_at=now,
        )
        self.db.add(issue)

        # Auto-add label based on issue_type
        label = await self.db.execute(select(Label).where(Label.name == issue_type))
        label_obj = label.scalar_one_or_none()
        if label_obj:
            await self.db.execute(
                issue_labels_table.insert().values(issue_id=issue.id, label_id=label_obj.id)
            )

        # Auto-assign to linked Flowy user
        if self.bot_user and self.bot_user.flowy_user_id:
            await self.db.execute(
                issue_assignees.insert().values(
                    issue_id=issue.id,
                    user_id=self.bot_user.flowy_user_id,
                    role="member",
                    assigned_at=now,
                )
            )

        await self.db.commit()

        return f"✅ 已创建{'Bug' if issue_type == 'bug' else '需求'}: **#{issue.id[:8]}** {title}"

    async def handle_update(self, args: list[str], quote: dict, frame: dict = None) -> str:
        issue_id = None

        # Try to get issue reference from args or quoted content
        if args and args[0].startswith("#"):
            issue_id = args[0][1:]
            args = args[1:]
        elif args and args[0].isdigit():
            issue_id = args[0]
            args = args[1:]
        elif quote.get("extracted_issue_ids"):
            issue_id = str(quote["extracted_issue_ids"][0])
        elif args:
            # Treat first arg as potential title search
            issue_id = args[0]
            args = args[1:]

        if not issue_id or len(args) < 2:
            return "❌ 用法: `/update <id或标题> <字段> <值>` 或引用包含 #ID 的消息"

        resolved = await self._resolve_issue(issue_id)
        if isinstance(resolved, str):
            return f"❌ 找不到问题: {issue_id}" if resolved == "not_found" else resolved
        issue = resolved

        field_name = args[0].lower()
        value = " ".join(args[1:])

        # Handle quoted content as value for description
        if field_name == "description" and quote.get("quoted_content"):
            value = quote["quoted_content"]

        allowed_fields = {
            "status": [
                "open",
                "in_progress",
                "resolved",
                "closed",
                "cancelled",
                "proposed",
                "accepted",
                "rejected",
            ],
            "priority": ["critical", "high", "medium", "low", "trivial"],
            "title": None,
            "description": None,
        }

        if field_name not in allowed_fields:
            return f"❌ 不支持的字段: {field_name}（可用: {', '.join(allowed_fields.keys())}）"

        if allowed_fields[field_name] and value not in allowed_fields[field_name]:
            return f"❌ {field_name} 的值必须是: {', '.join(allowed_fields[field_name])}"

        if field_name == "status" and value == "in_progress" and issue.status != "in_progress":
            from fastapi import HTTPException

            from app.services.schedule_capacity_service import ensure_capacity, issue_people

            try:
                await ensure_capacity(self.db, issue.id, await issue_people(self.db, issue.id))
            except HTTPException as exc:
                if isinstance(exc.detail, dict) and exc.detail.get("code") == "capacity_exceeded":
                    return "❌ 有负责人已有 3 项进行中任务，请先在排期甘特图选择替代任务后再插队。"
                raise

        old_value = getattr(issue, field_name, None)
        setattr(issue, field_name, value)
        issue.updated_at = datetime.now().isoformat()
        await self.db.commit()

        return f"✅ 已更新 #{issue.id[:8]}: {field_name} {old_value} → {value}"

    async def handle_close(self, args: list[str], quote: dict, frame: dict = None) -> str:
        issue_id = None

        # Try args first
        if args and args[0].startswith("#"):
            issue_id = args[0][1:]
            args = args[1:]
        elif args and args[0].isdigit():
            issue_id = args[0]
            args = args[1:]
        # Try quoted content
        elif quote.get("extracted_issue_ids"):
            issue_id = str(quote["extracted_issue_ids"][0])
        elif args:
            # Treat first arg as potential title search
            issue_id = args[0]
            args = args[1:]

        if not issue_id:
            return "❌ 用法: `/close <id或标题> [原因]` 或引用包含 #ID 的消息"

        resolved = await self._resolve_issue(issue_id)
        if isinstance(resolved, str):
            return f"❌ 找不到问题: {issue_id}" if resolved == "not_found" else resolved
        issue = resolved

        if issue.status in ("closed", "cancelled"):
            return f"⚠️ 问题 #{issue.id[:8]} 已经是关闭状态"

        issue.status = "closed"
        issue.updated_at = datetime.now().isoformat()
        await self.db.commit()

        reason = " ".join(args) if args else ""
        msg = f"✅ 已关闭 #{issue.id[:8]}: {issue.title}"
        if reason:
            msg += f"\n> 原因: {reason}"
        return msg

    async def handle_resolve(self, args: list[str], quote: dict, frame: dict = None) -> str:
        """Resolve an issue (status → resolved), distinct from close."""
        issue_id = None

        if args and args[0].startswith("#"):
            issue_id = args[0][1:]
            args = args[1:]
        elif args and args[0].isdigit():
            issue_id = args[0]
            args = args[1:]
        elif quote.get("extracted_issue_ids"):
            issue_id = str(quote["extracted_issue_ids"][0])
        elif args:
            issue_id = args[0]
            args = args[1:]

        if not issue_id:
            return "❌ 用法: `/解决 <id或标题> [说明]` 或引用包含 #ID 的消息"

        resolved = await self._resolve_issue(issue_id)
        if isinstance(resolved, str):
            return f"❌ 找不到问题: {issue_id}" if resolved == "not_found" else resolved
        issue = resolved

        if issue.status in ("resolved", "closed", "cancelled"):
            labels = {"resolved": "已解决", "closed": "已关闭", "cancelled": "已取消"}
            return f"⚠️ 问题 #{issue.id[:8]} 已经是{labels.get(issue.status, issue.status)}状态"

        issue.status = "resolved"
        issue.updated_at = datetime.now().isoformat()
        await self.db.commit()

        reason = " ".join(args) if args else ""
        msg = f"✅ 已解决 #{issue.id[:8]}: {issue.title}"
        if reason:
            msg += f"\n> 说明: {reason}"
        return msg

    async def handle_assign(self, args: list[str], quote: dict, frame: dict = None) -> str:
        issue_id = None
        if args and args[0].startswith("#"):
            issue_id = args[0][1:]
            args = args[1:]
        elif args and args[0].isdigit():
            issue_id = args[0]
            args = args[1:]
        elif quote.get("extracted_issue_ids"):
            issue_id = str(quote["extracted_issue_ids"][0])

        # If no issue_id yet, try to resolve first non-@ arg as title search
        if not issue_id and args and not args[0].startswith("@"):
            candidate = args[0]
            resolved = await self._resolve_issue(candidate)
            if isinstance(resolved, Issue):
                issue_id = resolved.id
                args = args[1:]
            elif isinstance(resolved, str) and resolved != "not_found":
                # Multiple matches or other error → show to user
                return resolved
            # else "not_found" → leave arg as-is, will be treated as assignee_name

        # Support @mention as assignee target
        assignee_name = None
        if args:
            assignee_name = args[0].lstrip("@")
            args = args[1:]
        elif quote.get("mentioned_list"):
            assignee_name = quote["mentioned_list"][0]
        elif quote.get("extracted_usernames"):
            assignee_name = quote["extracted_usernames"][0]

        # If only @mention provided (no issue_id), show issue list for selection
        if not issue_id and assignee_name:
            # Verify user exists first
            user_q = select(User).where(
                (User.username == assignee_name)
                | (User.display_name == assignee_name)
                | (User.nickname == assignee_name)
            )
            user_result = await self.db.execute(user_q)
            target_user = user_result.scalar_one_or_none()
            if not target_user:
                return f" 找不到用户: {assignee_name}"

            # Get open issues (limit 10)
            query = (
                select(Issue)
                .where(Issue.status.in_(["open", "in_progress", "proposed", "accepted"]))
                .order_by(Issue.created_at.desc())
                .limit(10)
            )
            result = await self.db.execute(query)
            issues = result.scalars().all()

            if not issues:
                return " 没有待处理的问题"

            # Build numbered list
            lines = [
                f"请选择要指派给 **{target_user.display_name or target_user.username}** 的问题：\n"
            ]
            for i, issue in enumerate(issues, 1):
                status_emoji = {
                    "open": "🟢",
                    "in_progress": "🔵",
                    "proposed": "🟡",
                    "accepted": "🔵",
                }.get(issue.status, "⚪")
                title = issue.title[:35] + "..." if len(issue.title) > 35 else issue.title
                lines.append(f"{i}. {status_emoji} **#{issue.id[:8]}** {title}")
            lines.append(f"\n回复数字序号完成指派（1-{len(issues)}）")

            # Store pending assignment in service
            from app.services.wechat_work_bot.service import bot_service

            bot_service._pending_assignments[self.wechat_user_id] = {
                "assignee_name": assignee_name,
                "issues": [(issue.id, issue.title) for issue in issues],
            }

            return "\n".join(lines)

        if not issue_id or not assignee_name:
            return " 用法: `/assign <id或标题> <用户名>` 或 @某人后发送 /assign"

        return await self._complete_assign(issue_id, assignee_name)

    async def _complete_assign(self, issue_id: str, assignee_name: str) -> str:
        """Complete the assignment after user selects from list.

        Lookup order:
        1. Check if assignee_name is a WeChat Work user ID in bot users table -> get flowy_user_id
        2. Try matching by Flowy username/display_name
        3. Treat as external WeChat Work user
        """

        resolved = await self._resolve_issue(issue_id)
        if isinstance(resolved, str):
            return f" 找不到问题: {issue_id}" if resolved == "not_found" else resolved
        issue = resolved

        # Step 1: Check if assignee_name is a WeChat Work user ID in bot users table
        bot_user_q = select(WeChatWorkBotUser).where(
            WeChatWorkBotUser.wechat_user_id == assignee_name
        )
        bot_user_result = await self.db.execute(bot_user_q)
        bot_user_match = bot_user_result.scalar_one_or_none()

        target_flowy_user_id = None
        target_wechat_user_id = None
        target_display_name = assignee_name

        if bot_user_match:
            # Found in bot users table
            target_wechat_user_id = bot_user_match.wechat_user_id
            if bot_user_match.flowy_user_id:
                target_flowy_user_id = bot_user_match.flowy_user_id
                flowy_user = await self.db.get(User, target_flowy_user_id)
                if flowy_user:
                    target_display_name = flowy_user.display_name or flowy_user.username

        if not target_flowy_user_id:
            # Step 2: Try matching by Flowy username/display_name
            user_q = select(User).where(
                (User.username == assignee_name)
                | (User.display_name == assignee_name)
                | (User.nickname == assignee_name)
            )
            user_result = await self.db.execute(user_q)
            flowy_user = user_result.scalar_one_or_none()

            if flowy_user:
                target_flowy_user_id = flowy_user.id
                target_display_name = flowy_user.display_name or flowy_user.username

        if target_flowy_user_id:
            # Assign to Flowy user - check if already assigned
            existing = await self.db.execute(
                select(issue_assignees).where(
                    (issue_assignees.c.issue_id == issue.id)
                    & (issue_assignees.c.user_id == target_flowy_user_id)
                )
            )
            if not existing.first():
                await self.db.execute(
                    issue_assignees.insert().values(
                        issue_id=issue.id,
                        user_id=target_flowy_user_id,
                        wechat_user_id=target_wechat_user_id,
                        role="member",
                        assigned_at=datetime.now().isoformat(),
                    )
                )
            issue.updated_at = datetime.now().isoformat()
            await self.db.commit()
            return f" 已将 #{issue.id[:8]} 指派给 {target_display_name}"
        else:
            # Step 3: External WeChat Work user - assign by wechat_user_id only
            existing = await self.db.execute(
                select(issue_assignees).where(
                    (issue_assignees.c.issue_id == issue.id)
                    & (issue_assignees.c.wechat_user_id == assignee_name)
                )
            )
            if not existing.first():
                await self.db.execute(
                    issue_assignees.insert().values(
                        issue_id=issue.id,
                        user_id=None,
                        wechat_user_id=assignee_name,
                        role="member",
                        assigned_at=datetime.now().isoformat(),
                    )
                )
            issue.updated_at = datetime.now().isoformat()
            await self.db.commit()
            return f" 已将 #{issue.id[:8]} 指派给外部人员 {assignee_name}"

    async def handle_test(self, args: list[str], quote: dict, frame: dict = None) -> str:
        from app.models.test import TestRequest, TestRun

        if not args:
            rows = (
                (
                    await self.db.execute(
                        select(TestRequest).order_by(TestRequest.updated_at.desc()).limit(10)
                    )
                )
                .scalars()
                .all()
            )
            if not rows:
                return "没有测试申请"
            return "\n".join(
                f"| {r.id[:8]} | {r.title[:24]} | {r.status} | {r.tester.display_name if r.tester else '待分配'} |"
                for r in rows
            )
        query_args = args[1:] if args[0].lower() == "report" else args
        query = " ".join(query_args).removeprefix("#").strip()
        if not query:
            return "用法：`/test <编号或标题>` 或 `/test report <编号或标题>`"
        request = (
            (await self.db.execute(select(TestRequest).where(TestRequest.id.startswith(query))))
            .scalars()
            .first()
        )
        if not request:
            request = (
                (
                    await self.db.execute(
                        select(TestRequest)
                        .where(TestRequest.title.like(f"%{query}%"))
                        .order_by(TestRequest.updated_at.desc())
                        .limit(1)
                    )
                )
                .scalars()
                .first()
            )
        if not request:
            return "没有找到测试申请"
        runs = (
            (
                await self.db.execute(
                    select(TestRun)
                    .where(TestRun.request_id == request.id)
                    .order_by(TestRun.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        status_names = {
            "submitted": "测试申请（待审核）",
            "queued": "等待测试",
            "testing": "测试中",
            "passed": "测试成功",
            "failed": "测试失败",
            "cancelled": "取消测试",
            "rejected": "不予以测试",
        }
        base = f"### 测试申请 #{request.id[:8]}\n- 标题：{request.title}\n- 状态：{status_names.get(request.status, request.status)}\n- 测试人员：{request.tester.display_name if request.tester else '待分配'}"
        application_detail = (
            "## 测试申请\n\n"
            + base.replace(f" #{request.id[:8]}", "")
            + f"\n\n### 测试目标\n\n{request.objective or '暂无'}"
            + f"\n\n### 预期效果\n\n{request.expected_effect or '暂无'}"
            + f"\n\n### 当前行为\n\n{request.current_behavior or '暂无'}"
        )
        report_content = "<!-- flowy-test-detail -->\n" + application_detail
        if runs:
            report_content += "\n\n## 测试报告（按最新到最早）"
            for index, run in enumerate(runs, 1):
                report_content += (
                    f"\n\n### 报告 {index} · {run.version or '未标记版本'} · "
                    f"{'通过' if run.status == 'passed' else '失败'}"
                    f"\n\n**测试方法**\n\n{run.method or '暂无'}"
                    f"\n\n**测试步骤**\n\n{run.steps or '暂无'}"
                    f"\n\n**测试结果**\n\n{run.result or '暂无'}"
                    f"\n\n**完整报告**\n\n{run.report or run.result or '暂无'}"
                )
        else:
            report_content += "\n\n## 测试报告\n\n暂无测试报告"
        return await self._temporary_detail(
            request.title,
            report_content,
            f"{request.title} · {status_names.get(request.status, request.status)}",
        )

    # ─── Comments ─────────────────────────────────────────────

    async def handle_comment(self, args: list[str], quote: dict, frame: dict = None) -> str:
        """Handle /comment command with image support."""
        issue_id = None

        # Get issue reference from args or quoted content
        if args and args[0].startswith("#"):
            issue_id = args[0][1:]
            args = args[1:]
        elif args and args[0].isdigit():
            issue_id = args[0]
            args = args[1:]
        elif quote.get("extracted_issue_ids"):
            issue_id = str(quote["extracted_issue_ids"][0])
        elif args:
            issue_id = args[0]
            args = args[1:]

        if not issue_id:
            return " 用法: `/comment <id或标题> [内容]` 或引用问题消息后发送 /comment"

        # Find the issue
        resolved = await self._resolve_issue(issue_id)
        if isinstance(resolved, str):
            return f" 找不到问题: {issue_id}" if resolved == "not_found" else resolved
        issue = resolved

        is_append = bool(args) and args[0].lower() in {"追加", "append"}
        if is_append:
            args = args[1:]
            if not self.bot_user or self.bot_user.role not in {"helper", "admin"}:
                return "⚠️ 追加描述需要协助人员或管理员权限"

        # Build comment body
        body_parts = []

        # Text from args
        if args:
            body_parts.append(" ".join(args))

        if is_append and quote.get("multiline_body"):
            body_parts.append(self._normalize_quoted_text(quote["multiline_body"]))

        # Quoted text content — regular comments retain their blockquote format,
        # while append mode writes the quoted source directly into the description.
        if quote.get("quoted_content"):
            normalized = self._normalize_quoted_text(quote["quoted_content"])
            if is_append:
                body_parts.append(normalized)
            else:
                body_parts.append("> " + normalized.replace("\n", "\n> "))

        # Media from main message or quoted content (image, file, video)
        body = frame.get("body", {}) if frame else {}
        media_info = None
        media_type = None

        # Check main message
        main_msgtype = body.get("msgtype", "")
        if main_msgtype in ("image", "file", "video"):
            media_info = body.get(main_msgtype, {})
            media_type = main_msgtype
        # Check quoted content
        elif quote.get("raw_quote"):
            raw_quote = quote["raw_quote"]
            raw_msgtype = raw_quote.get("msgtype", "")
            if raw_msgtype in ("image", "file", "video"):
                media_info = raw_quote.get(raw_msgtype, {})
                media_type = raw_msgtype

        if media_info:
            media_url = media_info.get("url", "")
            aes_key = media_info.get("aeskey", "")
            if media_url:
                bot_client = frame.get("_bot_client") if frame else None
                if aes_key and bot_client and hasattr(bot_client, "_ws_client"):
                    try:
                        import os

                        data, filename_hint = await bot_client._ws_client.download_file(
                            media_url, aes_key
                        )
                        # Resize images if over 500KB
                        if media_type == "image" and len(data) > 500 * 1024:
                            try:
                                import io

                                from PIL import Image

                                img = Image.open(io.BytesIO(data))
                                img.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
                                buf = io.BytesIO()
                                img.save(buf, format="PNG", optimize=True)
                                data = buf.getvalue()
                                if not filename_hint or not filename_hint.endswith(".png"):
                                    filename_hint = (filename_hint or "image") + ".png"
                            except ImportError:
                                pass
                        # Save to local disk
                        if os.environ.get("UPLOAD_DIR"):
                            attachments_dir = os.path.join(
                                os.environ["UPLOAD_DIR"], "bot_attachments"
                            )
                        else:
                            attachments_dir = os.path.join(
                                os.environ.get("STATIC_DIR", "static"), "bot_attachments"
                            )
                        os.makedirs(attachments_dir, exist_ok=True)
                        original_filename = normalize_attachment_name(filename_hint or media_type)
                        local_filename = encode_attachment_name(original_filename)
                        local_path = os.path.join(attachments_dir, local_filename)
                        with open(local_path, "wb") as f:
                            f.write(data)
                        # Use relative URL with appropriate markdown syntax
                        if media_type == "image":
                            body_parts.append(
                                f"![{original_filename}](attachment:{local_filename})"
                            )
                        else:
                            body_parts.append(f"[{original_filename}](attachment:{local_filename})")
                    except Exception as e:
                        logger.error(f"Failed to process {media_type}: {e}")
                        body_parts.append(f"[{media_type}]({media_url})")
                else:
                    body_parts.append(f"[{media_type}]({media_url})")

        if not body_parts:
            if is_append:
                return "❌ 用法: `/comment <id或标题> 追加 <内容>`，也可引用内容后发送"
            return " 请提供评论内容或引用消息"

        comment_body = "\n\n".join(body_parts)

        # Check if user has flowy_user_id (required for comments)
        if not self.bot_user or not self.bot_user.flowy_user_id:
            return " 评论功能需要绑定 Flowy 账号，请先联系管理员绑定"

        if is_append:
            issue.description = "\n\n".join(
                part for part in [issue.description, comment_body] if part
            )
            issue.updated_at = datetime.now().isoformat()
            await self.db.commit()
            return f"✅ 已追加到 #{issue.id[:8]} 的描述"

        # Create comment
        now = datetime.now().isoformat()
        comment = Comment(
            id=str(uuid.uuid4()),
            issue_id=issue.id,
            author_id=self.bot_user.flowy_user_id,
            body=comment_body,
            created_at=now,
            updated_at=now,
        )
        self.db.add(comment)
        issue.updated_at = now
        await self.db.commit()

        return f" 已评论 #{issue.id[:8]}"

    async def handle_priority(self, args: list[str], quote: dict, frame: dict = None) -> str:
        """Handle /priority command: /priority <id> <critical|high|medium|low|trivial>"""
        from datetime import datetime as dt

        issue_id = None
        if args and args[0].startswith("#"):
            issue_id = args[0][1:]
            args = args[1:]
        elif args and args[0].isdigit():
            issue_id = args[0]
            args = args[1:]
        elif quote.get("extracted_issue_ids"):
            issue_id = str(quote["extracted_issue_ids"][0])
        elif args and len(args) >= 2:
            issue_id = args[0]
            args = args[1:]

        if not issue_id or not args:
            return " 用法: `/priority <id或标题> <紧急|高|中|低|无关紧要>`"

        # Support both English and Chinese priority names
        priority_map = {
            "critical": "critical",
            "紧急": "critical",
            "high": "high",
            "高": "high",
            "medium": "medium",
            "中": "medium",
            "low": "low",
            "低": "low",
            "trivial": "trivial",
            "无关紧要": "trivial",
        }
        new_priority = priority_map.get(args[0].lower(), args[0].lower())
        if new_priority not in ("critical", "high", "medium", "low", "trivial"):
            return " 优先级必须是：紧急/高/中/低/无关紧要"

        resolved = await self._resolve_issue(issue_id)
        if isinstance(resolved, str):
            return f" 找不到问题: {issue_id}" if resolved == "not_found" else resolved
        issue = resolved

        old_priority = issue.priority
        issue.priority = new_priority
        issue.updated_at = dt.now().isoformat()
        await self.db.commit()

        priority_text = {
            "critical": "紧急",
            "high": "高",
            "medium": "中",
            "low": "低",
            "trivial": "无关紧要",
        }
        return f" 已将 #{issue.id[:8]} 优先级从 {priority_text.get(old_priority, old_priority)} 改为 {priority_text.get(new_priority, new_priority)}"

    # ─── Milestone ────────────────────────────────────────────

    async def handle_milestone(self, args: list[str], quote: dict, frame: dict = None) -> str:
        if not args:
            return await self._milestone_list()

        subcmd = args[0].lower()
        sub_args = args[1:]

        if subcmd == "list":
            return await self._milestone_list()

        elif subcmd == "create":
            if not sub_args:
                return "❌ 用法: `/milestone create <名称>`"
            name = " ".join(sub_args)
            now = datetime.now().isoformat()
            ms = Milestone(
                id=str(uuid.uuid4()),
                name=name,
                status="open",
                owner_id=self.bot_user.flowy_user_id,
                created_at=now,
                updated_at=now,
            )
            self.db.add(ms)
            await self.db.commit()
            return f"✅ 已创建里程碑: **{name}**"

        elif subcmd == "close":
            if not sub_args:
                return "❌ 用法: `/milestone close <id>`"
            ms_id = sub_args[0]
            query = select(Milestone).where(Milestone.id.startswith(ms_id))
            result = await self.db.execute(query)
            ms = result.scalar_one_or_none()
            if not ms:
                return f"❌ 找不到里程碑 {ms_id}"
            ms.status = "closed"
            ms.updated_at = datetime.now().isoformat()
            await self.db.commit()
            return f"✅ 已关闭里程碑: **{ms.name}**"

        elif subcmd == "stats":
            if not sub_args:
                return "❌ 用法: `/milestone stats <id或标题>`"
            return await self._milestone_view(" ".join(sub_args))

        elif subcmd == "add":
            if len(sub_args) < 2:
                return "❌ 用法: `/milestone add <里程碑名称或ID> <#issue_id>`"
            ms_query_text = sub_args[0]
            issue_id = sub_args[1].lstrip("#")
            return await self._milestone_link(ms_query_text, issue_id, link=True)

        elif subcmd == "remove":
            if len(sub_args) < 2:
                return "❌ 用法: `/milestone remove <里程碑名称或ID> <#issue_id>`"
            ms_query_text = sub_args[0]
            issue_id = sub_args[1].lstrip("#")
            return await self._milestone_link(ms_query_text, issue_id, link=False)

        else:
            # Treat args as title or ID prefix query
            return await self._milestone_view(" ".join(args))

    async def _milestone_list(self) -> str:
        """List all milestones as a markdown table."""
        query = (
            select(Milestone, User.display_name)
            .outerjoin(User, Milestone.owner_id == User.id)
            .order_by(Milestone.created_at.desc())
        )
        result = await self.db.execute(query)
        rows = result.all()

        if not rows:
            return "📭 暂无里程碑"

        status_emoji = {"open": "🟢", "published": "🔵", "closed": "⚫"}
        lines = [
            "## 🏁 里程碑列表\n",
            "| 状态 | 名称 | 负责人 | 截止日期 | 进度 |",
            "| --- | --- | --- | --- | --- |",
        ]

        for ms, owner_name in rows:
            emoji = status_emoji.get(ms.status, "⚪")

            total_q = select(func.count()).where(issue_milestones_table.c.milestone_id == ms.id)
            total = (await self.db.execute(total_q)).scalar() or 0

            closed_q = select(func.count()).where(
                issue_milestones_table.c.milestone_id == ms.id,
                Issue.id == issue_milestones_table.c.issue_id,
                Issue.status.in_(["closed", "resolved"]),
            )
            closed = (await self.db.execute(closed_q)).scalar() or 0

            progress = f"{round((closed / total) * 100)}% ({closed}/{total})" if total > 0 else "-"
            due = ms.due_date or "-"
            owner = owner_name or "-"

            lines.append(f"| {emoji} | {ms.name} | {owner} | {due} | {progress} |")

        return "\n".join(lines)

    async def _resolve_milestone(self, query_text: str) -> "Milestone | str":
        """Resolve a milestone by ID prefix or name fuzzy match.
        Returns the Milestone object on success, or an error message string.
        """
        result = await self.db.execute(select(Milestone).where(Milestone.id.startswith(query_text)))
        ms = result.scalar_one_or_none()
        if ms:
            return ms

        result = await self.db.execute(
            select(Milestone).where(Milestone.name.like(f"%{query_text}%"))
        )
        milestones = result.scalars().all()
        if len(milestones) == 1:
            return milestones[0]
        elif len(milestones) > 1:
            names = "\n".join(f"- {m.name} (ID: {m.id[:8]})" for m in milestones)
            return f"🔍 找到多个匹配的里程碑:\n{names}"
        return f"❌ 找不到里程碑: {query_text}"

    async def _milestone_link(self, ms_query_text: str, issue_id: str, link: bool) -> str:
        """Link or unlink an issue to/from a milestone."""
        resolved = await self._resolve_milestone(ms_query_text)
        if isinstance(resolved, str):
            return resolved
        ms = resolved

        # Find issue by ID prefix
        result = await self.db.execute(select(Issue).where(Issue.id.startswith(issue_id)))
        issue = result.scalar_one_or_none()
        if not issue:
            return f"❌ 找不到问题 #{issue_id}"

        # Check current association
        existing = await self.db.execute(
            select(issue_milestones_table).where(
                issue_milestones_table.c.milestone_id == ms.id,
                issue_milestones_table.c.issue_id == issue.id,
            )
        )
        already_linked = existing.first() is not None

        if link and already_linked:
            return f"⚠️ 问题 #{issue.id[:8]} 已在里程碑 **{ms.name}** 中"
        if not link and not already_linked:
            return f"⚠️ 问题 #{issue.id[:8]} 不在里程碑 **{ms.name}** 中"

        if link:
            await self.db.execute(
                issue_milestones_table.insert().values(issue_id=issue.id, milestone_id=ms.id)
            )
            await self.db.commit()
            return f"✅ 已将 #{issue.id[:8]} 关联到里程碑 **{ms.name}**"
        else:
            await self.db.execute(
                issue_milestones_table.delete().where(
                    issue_milestones_table.c.milestone_id == ms.id,
                    issue_milestones_table.c.issue_id == issue.id,
                )
            )
            await self.db.commit()
            return f"✅ 已将 #{issue.id[:8]} 从里程碑 **{ms.name}** 中移除"

    async def _milestone_view(self, query_text: str) -> str:
        """View milestone details, progress stats, and associated issues."""
        from datetime import datetime as dt
        from datetime import timedelta

        resolved = await self._resolve_milestone(query_text)
        if isinstance(resolved, str):
            return resolved
        ms = resolved

        # Owner name
        owner_name = "-"
        if ms.owner_id:
            owner_name = (
                await self.db.execute(select(User.display_name).where(User.id == ms.owner_id))
            ).scalar() or "-"

        # Status distribution (exclude cancelled)
        status_counts_q = (
            select(Issue.status, func.count())
            .join(issue_milestones_table, Issue.id == issue_milestones_table.c.issue_id)
            .where(issue_milestones_table.c.milestone_id == ms.id, Issue.status != "cancelled")
            .group_by(Issue.status)
        )
        status_counts = dict((await self.db.execute(status_counts_q)).all())

        total = sum(status_counts.values())
        closed = status_counts.get("closed", 0) + status_counts.get("resolved", 0)
        progress = round((closed / total) * 100) if total > 0 else 0

        status_emoji = {"open": "🟢", "published": "🔵", "closed": "⚫"}
        emoji = status_emoji.get(ms.status, "⚪")

        lines = [f"## 🏁 {ms.name}"]
        lines.append(f"**状态**: {emoji} {ms.status}")
        lines.append(f"**负责人**: {owner_name}")
        if ms.due_date:
            lines.append(f"**截止日期**: {ms.due_date}")
        if ms.description:
            lines.append(f"**描述**: {ms.description}")
        lines.append(f"**进度**: {progress}% ({closed}/{total})")

        status_labels = {
            "open": "待处理",
            "proposed": "提议",
            "in_progress": "进行中",
            "accepted": "已接受",
            "resolved": "已解决",
            "closed": "已关闭",
        }
        dist_parts = [f"{status_labels.get(s, s)}: {c}" for s, c in status_counts.items()]
        if dist_parts:
            lines.append(f"**分布**: {' / '.join(dist_parts)}")

        lines.append("")

        # Associated issues with time filter (same rules as handle_list)
        days_limit = 30
        cutoff_date = (dt.now() - timedelta(days=days_limit)).isoformat()

        issues_q = (
            select(Issue)
            .join(issue_milestones_table, Issue.id == issue_milestones_table.c.issue_id)
            .where(
                issue_milestones_table.c.milestone_id == ms.id,
                Issue.status != "cancelled",
                (Issue.status.in_(["open", "proposed", "in_progress", "accepted"]))
                | (Issue.updated_at >= cutoff_date),
            )
            .order_by(Issue.created_at.desc())
            .limit(50)
        )
        result = await self.db.execute(issues_q)
        issues = result.scalars().all()

        if issues:
            status_text = {
                "open": "[待处理]",
                "proposed": "[提议]",
                "in_progress": "[进行中]",
                "accepted": "[已接受]",
                "resolved": "[已解决]",
                "closed": "[已关闭]",
                "cancelled": "[已取消]",
                "rejected": "[已拒绝]",
            }
            priority_text = {
                "critical": "🔴紧急",
                "high": "🟠高",
                "medium": "中",
                "low": "低",
                "trivial": "⚪无关紧要",
            }

            def _resolve_end(issue) -> dt:
                if issue.status in ("resolved", "closed") and issue.closed_at:
                    try:
                        return dt.fromisoformat(issue.closed_at[:19])
                    except (ValueError, TypeError):
                        pass
                return dt.now()

            def format_row(issue):
                end = _resolve_end(issue)
                created = dt.fromisoformat(issue.created_at[:19])
                seconds = int((end - created).total_seconds())
                if seconds < 60:
                    duration = f"{seconds}秒"
                elif seconds < 3600:
                    duration = f"{seconds // 60}分"
                elif seconds < 86400:
                    duration = f"{seconds // 3600}时"
                else:
                    duration = f"{seconds // 86400}天"
                st = status_text.get(issue.status, f"[{issue.status}]")
                pt = priority_text.get(issue.priority, issue.priority)
                title = issue.title[:25] + ".." if len(issue.title) > 25 else issue.title
                return f"| {st} | #{issue.id[:8]} | {title} | {pt} | {duration} |"

            # Group by status category: 待处理 / 处理中 / 已处理
            group_defs = [
                ("🔴 待处理", ["open", "proposed"]),
                ("🔵 处理中", ["in_progress", "accepted"]),
                ("✅ 已处理", ["resolved", "closed", "cancelled", "rejected"]),
            ]

            table_header = "| 状态 | ID | 标题 | 优先级 | 耗时 |"
            table_sep = "| --- | --- | --- | --- | --- |"

            for group_label, group_statuses in group_defs:
                group_issues = [i for i in issues if i.status in group_statuses]
                if not group_issues:
                    continue
                lines.append(f"### {group_label} ({len(group_issues)})")
                lines.append(table_header)
                lines.append(table_sep)
                for issue in group_issues:
                    lines.append(format_row(issue))
                lines.append("")
        else:
            lines.append("_暂无关联问题_")

        return "\n".join(lines)

    # ─── User Management (admin only) ─────────────────────────

    async def handle_add_user(self, args: list[str], quote: dict, frame: dict = None) -> str:
        # Support @mention to get wechat_user_id
        wechat_id = None
        role = "viewer"
        if args:
            wechat_id = args[0].lstrip("@")
            if len(args) > 1 and args[1] in ("admin", "helper", "viewer"):
                role = args[1]
        elif quote.get("mentioned_list"):
            wechat_id = quote["mentioned_list"][0]
            if args and args[0] in ("admin", "helper", "viewer"):
                role = args[0]
        if not wechat_id:
            return " 用法: `/add_user <wechat_id> [role]` 或 @某人后发送 /add_user"

        if role not in ("admin", "helper", "viewer"):
            return " 角色必须是 admin/helper/viewer"

        # Check if user already exists
        existing = await self.db.execute(
            select(WeChatWorkBotUser).where(WeChatWorkBotUser.wechat_user_id == wechat_id)
        )
        if existing.scalar_one_or_none():
            return f" 用户 {wechat_id} 已存在，请使用 /set_role 修改角色"

        # Find matching Flowy user (optional — try by username)
        flowy_user_id = None
        user_q = select(User).where((User.username == wechat_id) | (User.nickname == wechat_id))
        user_result = await self.db.execute(user_q)
        flowy_user = user_result.scalar_one_or_none()
        if flowy_user:
            flowy_user_id = flowy_user.id

        now = datetime.now().isoformat()
        bot_user = WeChatWorkBotUser(
            id=str(uuid.uuid4()),
            wechat_user_id=wechat_id,
            flowy_user_id=flowy_user_id,
            role=role,
            created_at=now,
            updated_at=now,
        )
        self.db.add(bot_user)
        await self.db.commit()

        bound_msg = (
            f"，已关联 Flowy 账号 **{flowy_user.display_name or flowy_user.username}**"
            if flowy_user
            else "（未绑定 Flowy 账号）"
        )
        role_label = {"admin": "管理员", "helper": "协助人员", "viewer": "查看者"}.get(role, role)
        return f" 已添加用户 `{wechat_id}`，角色: {role_label}{bound_msg}"

    async def handle_remove_user(self, args: list[str], quote: dict, frame: dict = None) -> str:
        if not args:
            return "❌ 用法: `/remove_user <wechat_user_id>`"

        wechat_id = args[0].lstrip("@")
        query = select(WeChatWorkBotUser).where(WeChatWorkBotUser.wechat_user_id == wechat_id)
        result = await self.db.execute(query)
        bot_user = result.scalar_one_or_none()

        if not bot_user:
            return f"❌ 找不到用户 {wechat_id}"

        await self.db.delete(bot_user)
        await self.db.commit()
        return f"✅ 已移除用户 {wechat_id}"

    async def handle_set_role(self, args: list[str], quote: dict, frame: dict = None) -> str:
        if len(args) < 2:
            return "❌ 用法: `/set_role <wechat_user_id> <admin|helper|viewer>`"

        wechat_id = args[0].lstrip("@")
        new_role = args[1]

        if new_role not in ("admin", "helper", "viewer"):
            return "❌ 角色必须是 admin/helper/viewer"

        query = select(WeChatWorkBotUser).where(WeChatWorkBotUser.wechat_user_id == wechat_id)
        result = await self.db.execute(query)
        bot_user = result.scalar_one_or_none()

        if not bot_user:
            return f"❌ 找不到用户 {wechat_id}"

        bot_user.role = new_role
        bot_user.updated_at = datetime.now().isoformat()
        await self.db.commit()

        return f"✅ 已将 {wechat_id} 的角色设置为 {new_role}"

    async def handle_list_users(self, args: list[str], quote: dict, frame: dict = None) -> str:
        query = select(WeChatWorkBotUser)
        result = await self.db.execute(query)
        users = result.scalars().all()

        if not users:
            return " 暂无机器人用户，使用 `/add_user <wechat_id> [role]` 添加"

        role_emoji = {"admin": "👑", "helper": "🛠", "viewer": ""}
        lines = ["## 👥 机器人用户列表\n"]
        for u in users:
            emoji = role_emoji.get(u.role, "⚪")
            bound = ""
            if u.flowy_user_id:
                flowy_user = await self.db.get(User, u.flowy_user_id)
                if flowy_user:
                    bound = f" → {flowy_user.display_name or flowy_user.username}"
            else:
                bound = " _(未绑定)_"
            lines.append(f"{emoji} `{u.wechat_user_id}` — {u.role}{bound}")
        return "\n".join(lines)

    # ─── Binding ──────────────────────────────────────────────

    async def handle_bind(self, args: list[str], quote: dict, frame: dict = None) -> str:
        """Handle /bind <token> — available to unregistered users."""
        if not args:
            return "❌ 用法: `/bind <token>`\n\n请联系管理员生成绑定指令"

        token = args[0]
        result = verify_bind_token(token)

        if not result:
            return "⚠️ 绑定指令无效或已过期（有效期 10 分钟）\n\n请联系管理员重新生成"

        # Check if already bound
        existing = await self.db.execute(
            select(WeChatWorkBotUser).where(WeChatWorkBotUser.wechat_user_id == self.wechat_user_id)
        )
        if existing.scalar_one_or_none():
            return "⚠️ 您已绑定过 Flowy 账号，无需重复绑定"

        # Verify Flowy user exists
        flowy_user = await self.db.get(User, result["uid"])
        if not flowy_user:
            return "❌ 绑定的 Flowy 账号不存在"

        now = datetime.now().isoformat()
        bot_user = WeChatWorkBotUser(
            id=str(uuid.uuid4()),
            wechat_user_id=self.wechat_user_id,
            flowy_user_id=result["uid"],
            role=result["role"],
            created_at=now,
            updated_at=now,
        )
        self.db.add(bot_user)
        await self.db.commit()

        role_label = {"admin": "管理员", "helper": "协助人员", "viewer": "查看者"}.get(
            result["role"], result["role"]
        )
        return (
            f"✅ 绑定成功！\n\n"
            f"Flowy 账号: **{flowy_user.display_name or flowy_user.username}**\n"
            f"角色: {role_label}\n\n"
            f"发送 `/help` 查看可用指令"
        )

    # ─── Wiki / Knowledge Base ──────────────────────────────────

    async def handle_wiki(self, args: list[str], quote: dict, frame: dict = None) -> str:
        """Handle /wiki command — search, list, or add wiki pages.

        Usage:
        - /wiki — list recent wiki pages (public pages for unbound users)
        - /wiki add 标题 | 内容 — quick add a private wiki page (bound users)
        - /wiki 关键词 — search every public wiki page, no issue relation needed
        """
        from app.services import wiki_service

        user_id = self.bot_user.flowy_user_id if self.bot_user else None
        is_bound = bool(user_id)

        # No args: list recent pages
        if not args:
            import re as _re

            pages = await wiki_service.get_recent_pages_for_bot(self.db, user_id, limit=10)
            if not pages:
                hint = "使用 `/wiki add 标题 | 内容` 快速添加" if is_bound else "暂无公开知识库页面"
                return f"📚 暂无知识库页面\n\n{hint}"
            lines = ["📚 **最近的知识库页面**\n"]
            for p in pages:
                visibility = "🌐" if p.is_public else "🔒"
                # Prefer the explicit Markdown summary; body remains a fallback for
                # the recent-pages view only and is never used as a search key.
                text = p.summary or p.content or ""
                text = _re.sub(r"!\[[^\]]*\]\([^)]+\)", "", text)
                text = _re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
                text = _re.sub(r"[*_#>`\-|]", "", text)
                text = _re.sub(r"\n+", " ", text).strip()
                preview = (text[:80] + "...") if len(text) > 80 else text
                lines.append(f"{visibility} **{p.title}**")
                if preview:
                    lines.append(f"  _{preview}_")
                # Show attachments count
                img_count = len(_re.findall(r"!\[[^\]]*\]\([^)]+\)", p.content or ""))
                file_count = (
                    len(_re.findall(r"\[[^\]]+\]\(/api/v1/wiki/files/[^)]+\)", p.content or ""))
                    - img_count
                )
                if img_count or file_count:
                    parts = []
                    if img_count:
                        parts.append(f"🖼{img_count}图")
                    if file_count:
                        parts.append(f"📎{file_count}文件")
                    lines.append(f"  _({'  '.join(parts)})_")
            response = "\n".join(lines)
            return await self._temporary_detail(
                "最近的知识库页面", response, f"共 {len(pages)} 个页面", kind="wiki"
            )

        # /wiki add 标题 | 内容
        if args[0] == "add":
            if not is_bound:
                return "⚠️ 添加知识库页面需要绑定 Flowy 账号，请先使用 `/bind` 绑定；未绑定时仍可搜索公开知识库"
            raw = " ".join(args[1:])
            if "|" not in raw:
                return "❌ 用法: `/wiki add 标题 | 内容`\n\n例: `/wiki add Docker常用命令 | docker ps -a 查看所有容器`"
            parts = raw.split("|", 1)
            title = parts[0].strip()
            content = parts[1].strip() if len(parts) > 1 else ""
            if not title:
                return "❌ 标题不能为空"
            page = await wiki_service.create_page(
                self.db, owner_id=user_id, title=title, content=content
            )
            return f"✅ 知识库页面已创建\n\n**{page.title}**\n🔒 私密\n\n使用 `/wiki {title}` 搜索"

        # /wiki 关键词 — search. Every public page is searchable, regardless of
        # whether the reader shares an issue with the page owner. Bound users
        # additionally see their own and shared-with-them pages.
        keyword = " ".join(args)
        pages = await wiki_service.fuzzy_search(self.db, keyword, user_id, limit=10)

        if not pages:
            scope = "" if is_bound else "公开"
            return f"❌ 未找到与「{keyword}」相关的{scope}知识库页面"

        # Convert local wiki file paths to public URLs for inline display
        from app.utils.settings import get_frontend_url

        try:
            public_url = await get_frontend_url(self.db)
        except Exception:
            public_url = ""

        def _make_public_url(content: str) -> str:
            """Replace /api/v1/wiki/files/xxx with public URL."""
            if not public_url or not content:
                return content
            import re as _re

            return _re.sub(
                r"\(/api/v1/wiki/files/",
                f"({public_url}/api/v1/wiki/files/",
                content,
            )

        # Single result: return title + full content directly
        if len(pages) == 1:
            p = pages[0]
            content = _make_public_url(p.content or "_暂无内容_")
            return await self._temporary_detail(p.title, content, p.summary or None, kind="wiki")

        # Multiple results: numbered list for user selection
        lines = ["## 📚 知识库搜索结果\n", f"找到 **{len(pages)}** 条与「{keyword}」相关的页面\n"]
        for i, p in enumerate(pages, 1):
            owner_name = p.owner.display_name or p.owner.username if p.owner else "未知"
            visibility = "🌐" if p.is_public else "🔒"
            lines.append(f"### {i}. {visibility} {p.title}")
            lines.append(f"_{owner_name}_")
            if p.summary:
                summary = re.sub(r"\s+", " ", p.summary).strip()
                if len(summary) > 120:
                    summary = f"{summary[:120]}..."
                lines.append(f"> {summary}")

        lines.append("\n> 回复序号（如 `1`）查看完整内容")

        # Store pending results for numeric selection
        self.pending_wiki_results = [p.id for p in pages]

        return "\n".join(lines)

    # ─── Intranet File Search ────────────────────────────────────

    async def handle_file(self, args: list[str], quote: dict, frame: dict = None) -> str:
        r"""Handle /file command — search configured intranet sources for files.

        Supports regex patterns (e.g. /file \.pdf$) and plain keywords.
        Results sorted by modification time (newest first), max 10 shown.
        """
        if not args:
            return '❌ 用法: `/file 关键词1 关键词2 ...`\n\n支持多个关键词 OR 搜索（匹配任一即可）\n用引号包裹含空格的短语，如 `/file "service tmri" pdf`\n支持正则表达式，如 `/file \\.pdf$`\n\n搜索管理员配置的内网文件源'

        # Parse keywords: quoted phrases stay as a single term (e.g. "service tmri").
        # Uses a custom splitter (not shlex) so backslashes in regex like \.pdf$ are preserved.
        keywords = _parse_search_terms(" ".join(args))
        keywords = [kw for kw in keywords if kw]

        if not keywords:
            return "❌ 用法: `/file 关键词1 关键词2 ...`"

        # Load configured intranet sources
        from app.models.wechat_work_bot import IntranetSource
        from app.services.wechat_work_bot.file_token import generate_file_token
        from app.services.wechat_work_bot.intranet_auth import get_source_credentials
        from app.services.wechat_work_bot.intranet_parser import parse_source
        from app.utils.settings import get_frontend_url

        result = await self.db.execute(select(IntranetSource))
        sources = list(result.scalars().all())

        if not sources:
            return "❌ 暂无内网文件源\n\n请联系管理员配置内网文件地址"

        # Build matchers: each keyword tries regex first, falls back to substring.
        # A file matches if ANY keyword matches (OR logic).
        term_matchers: list[tuple[str, re.Pattern | None]] = []
        for kw in keywords:
            try:
                term_matchers.append((kw, re.compile(kw, re.IGNORECASE)))
            except re.error:
                term_matchers.append((kw, None))

        def matches(name: str) -> bool:
            name_lower = name.lower()
            for kw, pat in term_matchers:
                if pat is not None:
                    if pat.search(name):
                        return True
                else:
                    if kw.lower() in name_lower:
                        return True
            return False

        # Search across all sources
        all_matches: list[dict] = []
        errors: list[str] = []

        for source in sources:
            try:
                files = await parse_source(
                    source.url,
                    source.source_type,
                    auth=get_source_credentials(source),
                )
                matched = [f for f in files if matches(f["name"])]
                for m in matched:
                    token = generate_file_token(
                        source.id,
                        m["url"],
                        source.file_ttl_seconds,
                        filename=m.get("name"),
                        size=m.get("size"),
                    )
                    m["source_name"] = source.name
                    m["token"] = token
                all_matches.extend(matched)
            except Exception as e:
                logger.warning(f"Failed to parse source '{source.name}': {e}")
                errors.append(source.name)

        # Sort by mtime descending (newest first), entries without time go last
        all_matches.sort(
            key=lambda x: x.get("mtime") or "",
            reverse=True,
        )

        keyword_display = " / ".join(keywords)

        if not all_matches:
            error_hint = f"\n\n_部分源获取失败: {', '.join(errors)}_" if errors else ""
            return f"❌ 未找到与「{keyword_display}」匹配的文件{error_hint}"

        # Get frontend URL for download links
        try:
            frontend_url = await get_frontend_url(self.db)
        except Exception:
            frontend_url = ""

        # Build markdown response
        total = len(all_matches)
        shown = all_matches[:10]
        lines = [f"📁 找到 **{total}** 个匹配「{keyword_display}」的文件：\n"]

        for index, m in enumerate(shown, 1):
            if frontend_url:
                dl_url = f"{frontend_url}/api/v1/intranet/download/confirm?token={m['token']}"
            else:
                dl_url = f"/api/v1/intranet/download/confirm?token={m['token']}"
            name = m["name"]
            lines.extend(
                [
                    f"{index}. **{name}**",
                    f"   来源：{m['source_name']} · 大小：{_format_file_size(m.get('size'))}",
                    f"   [下载文件]({dl_url})",
                    "",
                ]
            )

        if total > 10:
            lines.append(f"\n> _仅显示最新 10 个，共 {total} 个匹配_")

        if errors:
            lines.append(f"\n> _部分源获取失败: {', '.join(errors)}_")

        return "\n".join(lines)

    # ─── Software Versions ─────────────────────────────────────

    async def handle_soft(self, args: list[str], quote: dict, frame: dict = None) -> str:
        """Handle /soft — query software components, release notes and download info.

        Usage:
        - /soft            — 列出所有软件组件及其最新版本说明/下载
        - /soft 名称/标识    — 查看指定组件最新 5 个版本
        - /soft [名称/标识] /all（或 --all） — 查看全部历史版本
        """
        from sqlalchemy.orm import selectinload

        from app.models.software import SoftwareComponent, SoftwareDependency, SoftwareVersion
        from app.services.wechat_work_bot.file_token import generate_file_token
        from app.utils.settings import get_frontend_url

        try:
            frontend_url = await get_frontend_url(self.db)
        except Exception:
            frontend_url = ""

        result = await self.db.execute(
            select(SoftwareComponent)
            .options(
                selectinload(SoftwareComponent.versions)
                .selectinload(SoftwareVersion.dependencies)
                .selectinload(SoftwareDependency.target_component)
            )
            .order_by(SoftwareComponent.updated_at.desc())
        )
        components = list(result.scalars().unique().all())

        if not components:
            return "📭 暂无软件版本信息\n\n请管理员在「软件版本管理」中录入组件与版本"

        def _download(v) -> str | None:
            """Human-friendly download line for a version, or None."""
            if v.artifact_type == "file" and v.stored_filename:
                token = generate_file_token("software", v.stored_filename)
                path = f"/api/v1/software/download/{v.stored_filename}/confirm?token={token}"
                url = f"{frontend_url}{path}" if frontend_url else path
                size = _format_file_size(int(v.file_size * 1024 * 1024)) if v.file_size else ""
                label = v.file_name or "下载"
                return f"[{label}]({url}){(' · ' + size) if size else ''}"
            if v.artifact_type == "url" and v.download_url:
                return f"[下载]({v.download_url})"
            return None

        async def _reply_with_latest_downloads(
            title: str, content: str, summary: str, selected: list
        ) -> str:
            reply = await self._temporary_detail(title, content, summary)
            overview, detail_link = reply.rsplit("\n\n", 1)
            downloads = []
            for component in selected[:10]:
                latest = component.versions[0] if component.versions else None
                label = f"**{component.name}** · " if len(selected) > 1 else ""
                if latest:
                    downloads.append(
                        f"{label}最新版本：v{latest.version}\n下载：{_download(latest) or '暂无下载地址'}"
                    )
                else:
                    downloads.append(f"{label}暂无版本")
            if len(selected) > 10:
                downloads.append("其余组件的最新下载地址请点击详情查看。")
            return "\n\n".join([overview, *downloads, detail_link])

        def _note_md(v, limit: int | None = 140) -> str | None:
            """Raw Markdown release note (optionally truncated for a preview).

            Keeps Markdown syntax intact so WeChat renders the note as Markdown.
            """
            note = (v.note or "").strip()
            if not note:
                return None
            if limit and len(note) > limit:
                cut = note[:limit]
                boundary = max(cut.rfind("\n"), cut.rfind("。"), cut.rfind(". "), cut.rfind("，"))
                if boundary >= limit * 0.6:
                    cut = cut[:boundary].rstrip()
                return cut.rstrip() + "\n  … _（完整说明请用 `/soft <标识>` 查看）_"
            return note

        def _version_block(v) -> list[str]:
            lines = [f"**v{v.version}** · 发布于 {v.published_at[:10] if v.published_at else '-'}"]
            dl = _download(v)
            if dl:
                lines.append(f"  · 下载 {dl}")
            note = _note_md(v, None if all_versions else 140)
            if note:
                lines.append("  · 说明:")
                lines.append(note)
            return lines

        all_flags = {"--all", "/all", "—all", "-a", "全部"}
        all_versions = any(arg.lower() in all_flags for arg in args)
        args = [arg for arg in args if arg.lower() not in all_flags]

        # ── No component: list every component ──
        if not args:
            lines = ["## 📦 软件版本总览\n"]
            for c in components:
                lines.append(f"### {c.name} (`{c.identifier}`)")
                versions = list(c.versions) if all_versions else list(c.versions[:1])
                if not versions:
                    lines.append("  _暂无版本_")
                else:
                    for version in versions:
                        lines.extend(_version_block(version))
                lines.append("")
            response = "\n".join(lines).rstrip()
            return await _reply_with_latest_downloads(
                "软件版本总览", response, f"共 {len(components)} 个软件组件", components
            )

        # ── Args: exact match by identifier (unique), else exact name ──
        keyword = " ".join(args).strip()
        kw = keyword.lower()
        # Prefer exact identifier match (identifiers are unique per component)
        by_id = [c for c in components if (c.identifier or "").lower() == kw]
        matches = by_id if by_id else [c for c in components if (c.name or "").lower() == kw]

        if not matches:
            return f"❌ 未找到与「{keyword}」匹配的软件组件\n\n可用 `/soft` 查看全部，或使用组件标识精确查询"

        # Multiple exact-name matches (重名) → disambiguate by identifier
        if len(matches) > 1 and not by_id:
            lines = [f"🔍 「{keyword}」存在 **{len(matches)}** 个重名组件，请用标识区分：\n"]
            for c in matches[:10]:
                lines.append(f"- **{c.name}**（标识: `{c.identifier}`）")
            lines.append("\n> 例: `/soft {identifier}`")
            return "\n".join(lines)

        # Single match → detailed version history
        if len(matches) == 1:
            c = matches[0]
            versions = list(c.versions)
            out = [f"## 📦 {c.name}"]
            out.append(f"> 标识: `{c.identifier}`")
            if c.description:
                out.append(f"> {c.description}")
            out.append("")
            out.append(f"共 **{len(versions)}** 个版本\n")
            if not versions:
                out.append("_暂无版本_")
            else:
                for v in versions if all_versions else versions[:5]:
                    out.append(f"### v{v.version}")
                    if v.published_at:
                        out.append(f"  发布时间: {v.published_at[:10]}")
                    dl = _download(v)
                    if dl:
                        out.append(f"  下载: {dl}")
                    note = (v.note or "").strip()
                    if note:
                        out.append("")
                        out.append("**说明:**")
                        out.append(note)
                    out.append("")
                if len(versions) > 5 and not all_versions:
                    out.append(
                        f"\n> _仅显示最新 5 个版本，共 {len(versions)} 个；使用 `/soft {c.identifier} /all` 查看全部_"
                    )
            response = "\n".join(out).rstrip()
            return await _reply_with_latest_downloads(
                c.name, response, c.description or f"共 {len(versions)} 个版本", [c]
            )

        # Multiple matches → show each component's latest version
        lines = [f"🔍 找到 **{len(matches)}** 个匹配的软件组件：\n"]
        for c in matches[:10]:
            lv = c.versions[0] if c.versions else None
            lines.append(f"### {c.name} (`{c.identifier}`)")
            if not lv:
                lines.append("  _暂无版本_")
            else:
                lines.extend(_version_block(lv))
            lines.append("")
        response = "\n".join(lines).rstrip()
        return await _reply_with_latest_downloads(
            "软件版本查询结果", response, f"找到 {len(matches)} 个匹配的软件组件", matches
        )
