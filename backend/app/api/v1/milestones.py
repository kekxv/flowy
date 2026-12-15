import logging
import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import bindparam, case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from app.core.dispatcher import dispatch
from app.database import get_db
from app.dependencies import get_current_user
from app.models.issue import Issue, issue_assignees, issue_milestones_table
from app.models.tracking import Milestone, TimeEntry
from app.models.user import User
from app.schemas.issue import (
    MilestoneCreate,
    MilestoneIssueReorder,
    MilestoneUpdate,
    ScheduleTaskStart,
)
from app.schemas.schedule_report import ScheduleReportRequest
from app.services.notifications.base import NotificationEvent
from app.services.schedule_report_service import render_schedule_report
from app.utils.settings import get_frontend_url

logger = logging.getLogger("uvicorn")

router = APIRouter(prefix="/milestones", tags=["milestones"])


@router.get("")
async def list_milestones(
    status_filter: str | None = None,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    query = select(Milestone)
    if status_filter:
        query = query.where(Milestone.status == status_filter)
    result = await db.execute(query.order_by(Milestone.created_at.desc()))
    milestones = list(result.scalars().all())

    # Batch-fetch issue counts per milestone in a single aggregate query
    stats_map: dict[str, tuple[int, int]] = {}
    if milestones:
        milestone_ids = [m.id for m in milestones]
        stats_query = (
            select(
                issue_milestones_table.c.milestone_id,
                func.count().label("total"),
                func.sum(
                    case(
                        (Issue.status.in_(["closed", "resolved"]), 1),
                        else_=0,
                    )
                ).label("closed"),
            )
            .join(Issue, Issue.id == issue_milestones_table.c.issue_id)
            .where(issue_milestones_table.c.milestone_id.in_(milestone_ids))
            .group_by(issue_milestones_table.c.milestone_id)
        )
        stats_result = await db.execute(stats_query)
        for row in stats_result.all():
            stats_map[row.milestone_id] = (row.total, int(row.closed or 0))

    data = []
    for m in milestones:
        total, closed = stats_map.get(m.id, (0, 0))
        progress = round((closed / total) * 100) if total > 0 else 0

        data.append(
            {
                "id": m.id,
                "name": m.name,
                "description": m.description,
                "owner_id": m.owner_id,
                "start_date": m.start_date,
                "due_date": m.due_date,
                "status": m.status,
                "total_issues": total,
                "closed_issues": closed,
                "progress": progress,
                "created_at": m.created_at,
                "updated_at": m.updated_at,
            }
        )
    return data


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_milestone(
    data: MilestoneCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    milestone = Milestone(
        id=str(uuid.uuid4()),
        name=data.name,
        description=data.description,
        start_date=data.start_date,
        due_date=data.due_date,
        owner_id=user.id,
    )
    db.add(milestone)
    await db.commit()
    await db.refresh(milestone)

    # Dispatch notification
    try:
        frontend_url = await get_frontend_url(db)
        await dispatch(
            db,
            NotificationEvent(
                event_type="milestone.created",
                title=f"Milestone created: {milestone.name}",
                summary=f"Created by {user.display_name or user.username}",
                detail_url=f"{frontend_url}/milestones/{milestone.id}",
                actor_name=user.display_name or user.username,
                resource_type="milestone",
                resource_id=milestone.id,
            ),
        )
        await db.commit()  # Persist notification logs
    except Exception as e:
        logger.warning(f"Failed to dispatch notification: {e}")

    return {
        "id": milestone.id,
        "name": milestone.name,
        "description": milestone.description,
        "owner_id": milestone.owner_id,
        "start_date": milestone.start_date,
        "due_date": milestone.due_date,
        "status": milestone.status,
        "progress": 0,
        "total_issues": 0,
        "closed_issues": 0,
    }


@router.put("/{milestone_id}")
async def update_milestone(
    milestone_id: str,
    data: MilestoneUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    m = await db.get(Milestone, milestone_id)
    if not m:
        raise HTTPException(status_code=404, detail="Milestone not found")
    # Permission: admin, owner, or creator can modify
    if user.role != "admin" and m.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the milestone owner can modify it")
    if data.owner_id is not None and user.role != "admin":
        raise HTTPException(status_code=403, detail="Only admin can change the owner")
    old_status = m.status
    if data.name is not None:
        m.name = data.name
    if data.description is not None:
        m.description = data.description
    if data.start_date is not None:
        m.start_date = data.start_date
    if data.due_date is not None:
        m.due_date = data.due_date
    if data.status is not None:
        m.status = data.status
    if data.owner_id is not None:
        m.owner_id = data.owner_id
    await db.commit()
    await db.refresh(m)

    # Dispatch notification on status change
    try:
        new_status = data.status
        if new_status and new_status != old_status:
            event_map = {
                "published": "milestone.published",
                "closed": "milestone.closed",
                "open": "milestone.reopened",
            }
            event_type = event_map.get(new_status, "milestone.updated")
            status_labels = {"published": "已发布", "closed": "已关闭", "open": "已重新打开"}
            frontend_url = await get_frontend_url(db)
            await dispatch(
                db,
                NotificationEvent(
                    event_type=event_type,
                    title=f"Milestone: {m.name}",
                    summary=f"{status_labels.get(new_status, new_status)} by {user.display_name or user.username}",
                    detail_url=f"{frontend_url}/milestones/{m.id}",
                    actor_name=user.display_name or user.username,
                    resource_type="milestone",
                    resource_id=m.id,
                ),
            )
            await db.commit()  # Persist notification logs
    except Exception as e:
        logger.warning(f"Failed to dispatch notification: {e}")

    return {
        "id": m.id,
        "name": m.name,
        "description": m.description,
        "start_date": m.start_date,
        "due_date": m.due_date,
        "status": m.status,
        "owner_id": m.owner_id,
    }


@router.delete("/{milestone_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_milestone(
    milestone_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    m = await db.get(Milestone, milestone_id)
    if not m:
        raise HTTPException(status_code=404)
    if user.role != "admin" and m.owner_id != user.id:
        raise HTTPException(status_code=403, detail="Only the milestone owner can delete it")
    await db.delete(m)
    await db.commit()


@router.get("/{milestone_id}/issues")
async def milestone_issues(
    milestone_id: str,
    db: AsyncSession = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    return await _milestone_issue_rows(db, milestone_id, user=_user)


async def _milestone_issue_rows(
    db: AsyncSession,
    milestone_id: str,
    user: User | None = None,
    issue_ids: list[str] | None = None,
) -> list[dict]:
    query = (
        select(Issue, issue_milestones_table.c.schedule_order)
        .options(noload(Issue.assignees), noload(Issue.labels), noload(Issue.milestones))
        .join(issue_milestones_table, Issue.id == issue_milestones_table.c.issue_id)
        .where(issue_milestones_table.c.milestone_id == milestone_id)
        .order_by(
            issue_milestones_table.c.schedule_order,
            Issue.created_at,
            Issue.id,
        )
    )
    if issue_ids is not None:
        query = query.where(Issue.id.in_(issue_ids))
    result = await db.execute(query)
    rows = result.all()
    issue_ids = [issue.id for issue, _ in rows]
    actual_time_by_issue: dict[str, int] = {}
    if issue_ids:
        totals = await db.execute(
            select(TimeEntry.issue_id, func.sum(TimeEntry.duration_ms))
            .where(TimeEntry.issue_id.in_(issue_ids))
            .group_by(TimeEntry.issue_id)
        )
        actual_time_by_issue = {issue_id: int(duration_ms or 0) for issue_id, duration_ms in totals}
    roles_by_issue: dict[str, set[str]] = {}
    people_by_issue: dict[str, dict[str, dict]] = {}
    if issue_ids:
        assignments = await db.execute(
            select(
                issue_assignees.c.issue_id,
                User.id,
                User.username,
                User.display_name,
                issue_assignees.c.role,
            )
            .join(User, User.id == issue_assignees.c.user_id)
            .where(issue_assignees.c.issue_id.in_(issue_ids))
            .order_by(User.username, User.id, issue_assignees.c.role)
        )
        for assigned_id, user_id, username, display_name, role in assignments:
            person = people_by_issue.setdefault(assigned_id, {}).setdefault(
                user_id,
                {
                    "id": user_id,
                    "username": username,
                    "display_name": display_name,
                    "roles": [],
                },
            )
            person["roles"].append(role)
            if user and user.id == user_id:
                roles_by_issue.setdefault(assigned_id, set()).add(role)
    return [
        {
            "id": issue.id,
            "title": issue.title,
            "status": issue.status,
            "priority": issue.priority,
            "issue_type": issue.issue_type,
            "start_date": issue.start_date,
            "due_date": issue.due_date,
            "created_at": issue.created_at,
            "schedule_order": schedule_order,
            "time_estimate_ms": issue.time_estimate_ms,
            "actual_time_ms": actual_time_by_issue.get(issue.id, 0),
            "assignees": list(people_by_issue.get(issue.id, {}).values()),
            "can_edit": bool(
                user
                and (
                    user.role == "admin"
                    or "project_lead" in roles_by_issue.get(issue.id, set())
                    or (issue.issue_type == "feature" and roles_by_issue.get(issue.id))
                )
            ),
        }
        for issue, schedule_order in rows
    ]


@router.get("/{milestone_id}/schedule")
async def milestone_schedule(
    milestone_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    q: str = Query("", max_length=500),
    assignee_id: str = "",
    issue_type: Literal["", "bug", "feature"] = "",
    status_scope: Literal["all", "active", "terminal"] = "all",
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if not await db.get(Milestone, milestone_id):
        raise HTTPException(status_code=404, detail="Milestone not found")
    terminal = Issue.status.in_(["closed", "resolved", "cancelled", "rejected"])
    base = (
        select(Issue.id)
        .join(issue_milestones_table, Issue.id == issue_milestones_table.c.issue_id)
        .where(issue_milestones_table.c.milestone_id == milestone_id)
    )
    active = base.where(~terminal).order_by(
        issue_milestones_table.c.schedule_order, Issue.created_at, Issue.id
    )
    first_active = await db.scalar(active.limit(1))
    last_active = await db.scalar(
        base.where(~terminal)
        .order_by(
            issue_milestones_table.c.schedule_order.desc(), Issue.created_at.desc(), Issue.id.desc()
        )
        .limit(1)
    )
    query = base
    if q.strip():
        query = query.where(Issue.title.contains(q.strip(), autoescape=True))
    if assignee_id == "unassigned":
        query = query.where(~Issue.assignees.any())
    elif assignee_id:
        query = query.where(Issue.assignees.any(User.id == assignee_id))
    if issue_type:
        query = query.where(Issue.issue_type == issue_type)
    if status_scope != "all":
        query = query.where(terminal if status_scope == "terminal" else ~terminal)
    total = await db.scalar(select(func.count()).select_from(query.subquery())) or 0
    ids = list(
        (
            await db.scalars(
                query.order_by(
                    case((terminal, 1), else_=0),
                    issue_milestones_table.c.schedule_order,
                    Issue.created_at,
                    Issue.id,
                )
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).all()
    )
    rows = await _milestone_issue_rows(db, milestone_id, user=user, issue_ids=ids)
    by_id = {row["id"]: row for row in rows}
    rows = [by_id[issue_id] for issue_id in ids]
    for row in rows:
        is_active = row["status"] not in {"closed", "resolved", "cancelled", "rejected"}
        row["can_move_up"] = is_active and row["id"] != first_active
        row["can_move_down"] = is_active and row["id"] != last_active
    # Aggregate over the whole milestone, independently of current page and filters.
    assignments = await db.execute(
        select(
            User.id,
            User.username,
            User.display_name,
            issue_assignees.c.role,
            func.count(func.distinct(Issue.id)),
        )
        .select_from(issue_assignees)
        .join(User, User.id == issue_assignees.c.user_id)
        .join(Issue, Issue.id == issue_assignees.c.issue_id)
        .join(issue_milestones_table, Issue.id == issue_milestones_table.c.issue_id)
        .where(issue_milestones_table.c.milestone_id == milestone_id)
        .group_by(User.id, User.username, User.display_name, issue_assignees.c.role)
        .order_by(User.username, User.id, issue_assignees.c.role)
    )
    participants: dict[str, dict] = {}
    for person_id, username, name, role, _ in assignments:
        person = participants.setdefault(
            person_id,
            {
                "id": person_id,
                "username": username,
                "display_name": name,
                "roles": [],
            },
        )
        person["roles"].append(role)
    counts = await db.execute(
        select(issue_assignees.c.user_id, func.count(func.distinct(Issue.id)))
        .select_from(issue_assignees)
        .join(Issue, Issue.id == issue_assignees.c.issue_id)
        .join(issue_milestones_table, Issue.id == issue_milestones_table.c.issue_id)
        .where(issue_milestones_table.c.milestone_id == milestone_id)
        .group_by(issue_assignees.c.user_id)
    )
    for person_id, count in counts:
        participants[person_id]["task_count"] = count
    return {
        "items": rows,
        "meta": {"page": page, "page_size": page_size, "total": total},
        "participants": list(participants.values()),
    }


@router.post("/{milestone_id}/issues/{issue_id}/reorder")
async def reorder_milestone_issue(
    milestone_id: str,
    issue_id: str,
    data: MilestoneIssueReorder,
    return_rows: bool = Query(True),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    link = await db.execute(
        select(issue_milestones_table.c.issue_id).where(
            issue_milestones_table.c.milestone_id == milestone_id,
            issue_milestones_table.c.issue_id == issue_id,
        )
    )
    if link.first() is None:
        raise HTTPException(status_code=404, detail="Issue is not in this milestone")

    from app.api.v1.issues import _check_issue_permission

    await _check_issue_permission(issue_id, user, db)

    # Acquire the milestone write lock before reading its queue. A no-op UPDATE
    # serializes concurrent reorder requests on SQLite as well as PostgreSQL.
    await db.execute(
        update(Milestone)
        .where(Milestone.id == milestone_id)
        .values(updated_at=Milestone.updated_at)
    )

    rows = await db.execute(
        select(Issue.id, Issue.status)
        .join(issue_milestones_table, Issue.id == issue_milestones_table.c.issue_id)
        .where(issue_milestones_table.c.milestone_id == milestone_id)
        .order_by(
            issue_milestones_table.c.schedule_order,
            Issue.created_at,
            Issue.id,
        )
    )
    all_rows = list(rows.all())
    terminal_statuses = {"closed", "resolved", "cancelled", "rejected"}
    active = [row for row in all_rows if row.status not in terminal_statuses]
    terminal = [row for row in all_rows if row.status in terminal_statuses]
    index = next((i for i, row in enumerate(active) if row.id == issue_id), None)
    if index is None:
        raise HTTPException(status_code=409, detail="Terminal issues cannot be reordered")

    current = active.pop(index)
    if data.direction == "top":
        active.insert(0, current)
    elif data.direction == "up":
        active.insert(max(index - 1, 0), current)
    else:
        active.insert(min(index + 1, len(active)), current)

    await db.execute(
        update(issue_milestones_table)
        .where(
            issue_milestones_table.c.milestone_id == milestone_id,
            issue_milestones_table.c.issue_id == bindparam("queued_issue_id"),
        )
        .values(schedule_order=bindparam("queued_order")),
        [
            {"queued_issue_id": row.id, "queued_order": order}
            for order, row in enumerate(active + terminal)
        ],
    )
    await db.commit()
    if not return_rows:
        return {"ok": True}
    return await _milestone_issue_rows(db, milestone_id, user=user)


@router.post("/{milestone_id}/issues/{issue_id}/start")
async def start_scheduled_issue(
    milestone_id: str,
    issue_id: str,
    data: ScheduleTaskStart,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from app.api.v1.issues import _check_issue_permission
    from app.models.tracking import IssueAssigneeLog
    from app.services.schedule_capacity_service import capacity_conflicts, issue_people, lock_people

    linked = await db.scalar(
        select(issue_milestones_table.c.issue_id).where(
            issue_milestones_table.c.milestone_id == milestone_id,
            issue_milestones_table.c.issue_id == issue_id,
        )
    )
    if not linked:
        raise HTTPException(status_code=404, detail="Issue is not in this milestone")
    await _check_issue_permission(issue_id, user, db)
    person_ids = await issue_people(db, issue_id)
    if not person_ids:
        raise HTTPException(status_code=422, detail="Assign participants before starting a task")
    replacement_ids = set(data.replacement_ids)
    if issue_id in replacement_ids:
        raise HTTPException(status_code=422, detail="A task cannot replace itself")
    # The incoming task's people are locked before checking the global capacity.
    # Every normal in-progress status/assignment update takes the same locks.
    await lock_people(db, person_ids)
    issue = await db.get(Issue, issue_id, populate_existing=True)
    if not issue or issue.status not in {"open", "accepted", "in_progress"}:
        raise HTTPException(status_code=409, detail="Only pending or in-progress tasks may start")
    conflicts = await capacity_conflicts(db, issue_id, person_ids)
    available = {task["id"] for person in conflicts for task in person["tasks"]}
    if replacement_ids - available:
        raise HTTPException(
            status_code=422, detail="Replacement must be a current task of a full participant"
        )
    for replacement_id in replacement_ids:
        await _check_issue_permission(replacement_id, user, db)
    remaining = await capacity_conflicts(db, issue_id, person_ids, replacement_ids)
    if remaining:
        for person in remaining:
            for task in person["tasks"]:
                try:
                    await _check_issue_permission(task["id"], user, db)
                    task["can_replace"] = True
                except HTTPException:
                    task["can_replace"] = False
        raise HTTPException(
            status_code=409, detail={"code": "capacity_exceeded", "limit": 3, "people": remaining}
        )
    # No state or queue changes occur before every replacement is valid.
    for replacement_id in sorted(replacement_ids):
        await db.execute(
            update(Issue).where(Issue.id == replacement_id).values(status="open", closed_at=None)
        )
        db.add(
            IssueAssigneeLog(
                issue_id=replacement_id,
                user_id=user.id,
                role="open",
                action="status_changed",
                changed_by=user.id,
            )
        )
    await db.execute(
        update(Issue).where(Issue.id == issue_id).values(status="in_progress", closed_at=None)
    )
    if issue.status != "in_progress":
        db.add(
            IssueAssigneeLog(
                issue_id=issue_id,
                user_id=user.id,
                role="in_progress",
                action="status_changed",
                changed_by=user.id,
            )
        )
    # Reuse the serialized queue operation, which commits this entire transaction.
    await reorder_milestone_issue(
        milestone_id,
        issue_id,
        MilestoneIssueReorder(direction="top"),
        return_rows=False,
        db=db,
        user=user,
    )
    return {"ok": True, "paused_ids": sorted(replacement_ids)}


@router.post("/{milestone_id}/reports/generate")
async def generate_milestone_report(
    milestone_id: str,
    data: ScheduleReportRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    milestone = await db.get(Milestone, milestone_id)
    if not milestone:
        raise HTTPException(status_code=404, detail="Milestone not found")
    rows = await _milestone_issue_rows(db, milestone_id, user=user)
    now = datetime.now().astimezone()
    return render_schedule_report(
        milestone.name,
        rows,
        data.template_key,
        data.start_date,
        data.end_date,
        data.language,
        now.isoformat(),
        now.date().isoformat(),
    )
