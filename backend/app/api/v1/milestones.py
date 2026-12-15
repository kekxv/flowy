import logging
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dispatcher import dispatch
from app.database import get_db
from app.dependencies import get_current_user
from app.models.issue import Issue, issue_assignees, issue_milestones_table
from app.models.tracking import Milestone, TimeEntry
from app.models.user import User
from app.schemas.issue import MilestoneCreate, MilestoneIssueReorder, MilestoneUpdate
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
    db: AsyncSession, milestone_id: str, user: User | None = None
) -> list[dict]:
    result = await db.execute(
        select(Issue, issue_milestones_table.c.schedule_order)
        .join(issue_milestones_table, Issue.id == issue_milestones_table.c.issue_id)
        .where(issue_milestones_table.c.milestone_id == milestone_id)
        .order_by(
            issue_milestones_table.c.schedule_order,
            Issue.created_at,
            Issue.id,
        )
    )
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
    if user and issue_ids:
        roles = await db.execute(
            select(issue_assignees.c.issue_id, issue_assignees.c.role).where(
                issue_assignees.c.issue_id.in_(issue_ids),
                issue_assignees.c.user_id == user.id,
            )
        )
        for assigned_id, role in roles:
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


@router.post("/{milestone_id}/issues/{issue_id}/reorder")
async def reorder_milestone_issue(
    milestone_id: str,
    issue_id: str,
    data: MilestoneIssueReorder,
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

    rows = await db.execute(
        select(Issue, issue_milestones_table.c.schedule_order)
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
    active = [row for row in all_rows if row[0].status not in terminal_statuses]
    terminal = [row for row in all_rows if row[0].status in terminal_statuses]
    index = next((i for i, row in enumerate(active) if row[0].id == issue_id), None)
    if index is None:
        raise HTTPException(status_code=409, detail="Terminal issues cannot be reordered")

    current = active.pop(index)
    if data.direction == "top":
        active.insert(0, current)
    elif data.direction == "up":
        active.insert(max(index - 1, 0), current)
    else:
        active.insert(min(index + 1, len(active)), current)

    for order, (issue, _) in enumerate(active + terminal):
        await db.execute(
            update(issue_milestones_table)
            .where(
                issue_milestones_table.c.milestone_id == milestone_id,
                issue_milestones_table.c.issue_id == issue.id,
            )
            .values(schedule_order=order)
        )
    await db.commit()
    return await _milestone_issue_rows(db, milestone_id, user=user)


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
