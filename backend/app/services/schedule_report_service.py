"""Deterministic, localized Markdown reports from live milestone data."""

import re
from datetime import date

TEMPLATE_TITLES = {
    "weekly_schedule": ("周排期汇报", "Weekly schedule report"),
    "milestone_delivery": ("里程碑交付报告", "Milestone delivery report"),
    "risk_register": ("逾期与超支风险清单", "Overdue and estimate risk register"),
}
TERMINAL = {"resolved", "closed", "cancelled", "rejected"}


def _cell(text: str) -> str:
    return re.sub(
        r"([\\`*_{}\[\]()#+.!|<>~])",
        r"\\\1",
        text.replace("\n", " ").replace("\r", " "),
    )


def render_schedule_report(
    milestone_name: str,
    issues: list[dict],
    template_key: str,
    start_date: str,
    end_date: str,
    language: str,
    generated_at: str,
    today: str,
) -> dict:
    zh = language == "zh"

    def label(chinese: str, english: str) -> str:
        return chinese if zh else english

    def hours(value: int) -> str:
        return f"{value / 3600000:.1f}h"

    scheduled = [
        i
        for i in issues
        if i.get("start_date")
        and i.get("due_date")
        and i["start_date"][:10] <= end_date
        and i["due_date"][:10] >= start_date
    ]
    unscheduled = [i for i in issues if not i.get("start_date") or not i.get("due_date")]
    done = sum(i["status"] in {"closed", "resolved"} for i in scheduled)
    progress = round(done * 100 / len(scheduled)) if scheduled else 0
    overdue = [i for i in scheduled if i["status"] not in TERMINAL and i["due_date"][:10] < today]
    overrun = [
        i
        for i in scheduled
        if i["status"] not in TERMINAL
        and i.get("time_estimate_ms", 0) > 0
        and i.get("actual_time_ms", 0) > i["time_estimate_ms"]
    ]
    title = TEMPLATE_TITLES[template_key][0 if zh else 1]
    lines = [
        f"# {title}",
        "",
        f"{label('里程碑', 'Milestone')}: {_cell(milestone_name)}",
        f"{label('统计范围', 'Reporting range')}: {start_date} → {end_date}",
        f"{label('生成时间', 'Generated at')}: {generated_at}",
        "",
        f"## {label('排期概览', 'Schedule overview')}",
        f"- {label('任务', 'Tasks')}: {len(scheduled)}; {label('问题', 'Bugs')}: {sum(i['issue_type'] == 'bug' for i in scheduled)}; {label('需求', 'Requirements')}: {sum(i['issue_type'] == 'feature' for i in scheduled)}",
        f"- {label('已完成', 'Completed')}: {done}/{len(scheduled)} ({progress}%)",
        f"- {label('预估工时', 'Estimated time')}: {hours(sum(i.get('time_estimate_ms', 0) for i in scheduled))}",
        f"- {label('累计实际工时', 'Cumulative actual time')}: {hours(sum(i.get('actual_time_ms', 0) for i in scheduled))}",
    ]

    def table(rows: list[dict]) -> list[str]:
        if not rows:
            return [label("暂无任务。", "No tasks.")]
        out = [
            label(
                "| 类型 | 任务 | 参与人 | 状态 | 开始 | 截止 | 预估 | 累计实际 |",
                "| Type | Task | Participants | Status | Start | Due | Estimate | Cumulative actual |",
            ),
            "|---|---|---|---|---|---|---:|---:|",
        ]
        statuses = {
            "open": ("待处理", "Open"),
            "in_progress": ("进行中", "In progress"),
            "proposed": ("待审核", "Proposed"),
            "accepted": ("已接受", "Accepted"),
            "closed": ("已关闭", "Closed"),
            "resolved": ("已解决", "Resolved"),
            "cancelled": ("已取消", "Cancelled"),
            "rejected": ("已拒绝", "Rejected"),
        }
        for issue in rows:
            kind = (
                label("需求", "Requirement")
                if issue["issue_type"] == "feature"
                else label("问题", "Bug")
            )
            status = statuses.get(issue["status"], (issue["status"], issue["status"]))[
                0 if zh else 1
            ]
            roles = {
                "project_lead": "项目负责人",
                "backend_dev": "后端开发",
                "frontend_dev": "前端开发",
                "tester": "测试人员",
                "member": "成员",
                "ui_designer": "UI设计",
                "devops": "运维",
                "clerk": "文员",
            }
            people = "; ".join(
                f"{p['display_name'] or p['username']} ({'/'.join(roles.get(r, r) if zh else r for r in p['roles'])})"
                for p in issue.get("assignees", [])
            ) or label("未分配", "Unassigned")
            out.append(
                f"| {kind} | {_cell(issue['title'])} | {_cell(people)} | {_cell(status)} | {issue.get('start_date') or '—'} | {issue.get('due_date') or '—'} | {hours(issue.get('time_estimate_ms', 0))} | {hours(issue.get('actual_time_ms', 0))} |"
            )
        return out

    if template_key == "weekly_schedule":
        lines += ["", f"## {label('本期排期', 'Period schedule')}", *table(scheduled)]
    elif template_key == "milestone_delivery":
        lines += [
            "",
            f"## {label('已交付', 'Delivered')}",
            *table([i for i in scheduled if i["status"] in {"closed", "resolved"}]),
            "",
            f"## {label('待交付与其他任务', 'Pending delivery and other tasks')}",
            *table([i for i in scheduled if i["status"] not in {"closed", "resolved"}]),
        ]
    lines += ["", f"## {label('逾期与超支风险', 'Overdue and estimate risks')}"]
    if not overdue and not overrun:
        lines.append(label("暂无逾期或工时超支任务。", "No overdue tasks or estimate overruns."))
    for issue in overdue:
        days = (date.fromisoformat(today) - date.fromisoformat(issue["due_date"][:10])).days
        lines.append(
            f"- {_cell(issue['title'])}: {label('逾期', 'Overdue')} {days} {label('天', 'days')}"
        )
    for issue in overrun:
        lines.append(
            f"- {_cell(issue['title'])}: {label('工时超支', 'Over estimate')} {hours(issue['actual_time_ms'] - issue['time_estimate_ms'])}"
        )
    lines += [
        "",
        f"## {label('未排期', 'Unscheduled')}",
        *table(unscheduled),
        "",
        label(
            "统计口径：完成指已解决或已关闭；实际工时为已记录的累计工时，多人任务只统计一次；未排期任务单列，不计入排期汇总；日期范围按计划起止日期交集筛选。",
            "Method: completed means resolved or closed. Actual time is cumulative recorded time. Shared tasks are counted once. Unscheduled tasks are listed separately and excluded from schedule totals. Scheduled tasks overlap the selected reporting dates.",
        ),
    ]
    return {
        "title": title,
        "content": "\n".join(lines),
        "generated_at": generated_at,
        "start_date": start_date,
        "end_date": end_date,
        "milestone_name": milestone_name,
    }
