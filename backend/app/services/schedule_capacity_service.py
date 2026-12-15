"""Global per-person in-progress capacity shared by status and queue actions."""

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.issue import Issue, issue_assignees
from app.models.user import User

TASK_LIMIT = 3


async def lock_people(db: AsyncSession, person_ids: set[str]) -> None:
    # Stable lock order avoids deadlocks for tasks sharing several participants.
    for person_id in sorted(person_ids):
        await db.execute(
            update(User).where(User.id == person_id).values(updated_at=User.updated_at)
        )


async def issue_people(db: AsyncSession, issue_id: str) -> set[str]:
    return set(
        (
            await db.scalars(
                select(issue_assignees.c.user_id).where(issue_assignees.c.issue_id == issue_id)
            )
        ).all()
    )


async def capacity_conflicts(
    db: AsyncSession, issue_id: str, person_ids: set[str], excluded_ids: set[str] | None = None
) -> list[dict]:
    if not person_ids:
        return []
    excluded = (excluded_ids or set()) | {issue_id}
    rows = await db.execute(
        select(User.id, User.username, User.display_name, Issue.id, Issue.title)
        .select_from(issue_assignees)
        .join(User, User.id == issue_assignees.c.user_id)
        .join(Issue, Issue.id == issue_assignees.c.issue_id)
        .where(User.id.in_(person_ids), Issue.status == "in_progress", ~Issue.id.in_(excluded))
        .distinct()
        .order_by(User.id, Issue.id)
    )
    people: dict[str, dict] = {}
    for user_id, username, name, task_id, title in rows:
        person = people.setdefault(
            user_id, {"user_id": user_id, "name": name or username, "tasks": []}
        )
        person["tasks"].append({"id": task_id, "title": title})
    result = []
    for person in people.values():
        count = len(person["tasks"])
        if count >= TASK_LIMIT:
            result.append(
                {**person, "active_count": count, "required_replacements": count - TASK_LIMIT + 1}
            )
    return result


async def ensure_capacity(db: AsyncSession, issue_id: str, person_ids: set[str]) -> None:
    await lock_people(db, person_ids)
    conflicts = await capacity_conflicts(db, issue_id, person_ids)
    if conflicts:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "capacity_exceeded",
                "limit": TASK_LIMIT,
                "people": conflicts,
            },
        )
