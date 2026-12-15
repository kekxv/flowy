"""Tests for milestone schedule APIs."""

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


def _build_transport(db_session):
    from app.database import get_db

    app.dependency_overrides[get_db] = lambda: (yield db_session)
    return ASGITransport(app=app, raise_app_exceptions=True)


async def _login(client, username="admin"):
    response = await client.post(
        "/api/v1/auth/login",
        json={"username_or_email": username, "password": "password123"},
    )
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _add_milestone(db_session, milestone_id, owner_id):
    from app.models.tracking import Milestone

    db_session.add(
        Milestone(
            id=milestone_id,
            name=milestone_id,
            description="",
            status="open",
            owner_id=owner_id,
        )
    )
    await db_session.flush()


async def _add_issue(
    db_session,
    issue_id,
    reporter_id,
    *,
    status="open",
    estimate=0,
    created_at="2026-01-01T00:00:00",
):
    from app.models.issue import Issue

    db_session.add(
        Issue(
            id=issue_id,
            title=issue_id,
            description="",
            issue_type="feature" if issue_id.startswith("feature") else "bug",
            status=status,
            priority="high",
            reporter_id=reporter_id,
            start_date="2026-06-01",
            due_date="2026-06-10",
            time_estimate_ms=estimate,
            created_at=created_at,
        )
    )
    await db_session.flush()


async def _link_issue(db_session, milestone_id, issue_id):
    from sqlalchemy import func, select

    from app.models.issue import issue_milestones_table

    last_order = await db_session.scalar(
        select(func.max(issue_milestones_table.c.schedule_order)).where(
            issue_milestones_table.c.milestone_id == milestone_id
        )
    )

    await db_session.execute(
        issue_milestones_table.insert().values(
            milestone_id=milestone_id,
            issue_id=issue_id,
            schedule_order=(last_order if last_order is not None else -1) + 1,
        )
    )


@pytest.mark.asyncio
async def test_milestone_issue_rows_include_order_estimate_and_actual_time(
    db_session, test_user, test_admin
):
    from app.models.tracking import TimeEntry

    await _add_milestone(db_session, "milestone-a", test_admin.id)
    await _add_issue(
        db_session, "bug-first", test_admin.id, estimate=3_600_000, created_at="2026-01-01T00:00:00"
    )
    await _add_issue(
        db_session,
        "feature-second",
        test_admin.id,
        estimate=7_200_000,
        created_at="2026-01-02T00:00:00",
    )
    await _link_issue(db_session, "milestone-a", "bug-first")
    await _link_issue(db_session, "milestone-a", "feature-second")
    db_session.add_all(
        [
            TimeEntry(
                id="entry-1", user_id=test_user.id, issue_id="bug-first", duration_ms=1_200_000
            ),
            TimeEntry(
                id="entry-2", user_id=test_user.id, issue_id="bug-first", duration_ms=600_000
            ),
            TimeEntry(
                id="entry-3", user_id=test_user.id, issue_id="feature-second", duration_ms=900_000
            ),
        ]
    )
    await db_session.commit()

    async with AsyncClient(
        transport=_build_transport(db_session), base_url="http://test"
    ) as client:
        response = await client.get(
            "/api/v1/milestones/milestone-a/issues", headers=await _login(client)
        )

    assert response.status_code == 200
    assert [row["id"] for row in response.json()] == ["bug-first", "feature-second"]
    assert [row["schedule_order"] for row in response.json()] == [0, 1]
    assert [row["time_estimate_ms"] for row in response.json()] == [3_600_000, 7_200_000]
    assert [row["actual_time_ms"] for row in response.json()] == [1_800_000, 900_000]


@pytest.mark.asyncio
async def test_reorder_changes_only_this_milestone_and_keeps_terminal_rows_last(
    db_session, test_user, test_admin
):
    await _add_milestone(db_session, "milestone-a", test_admin.id)
    await _add_milestone(db_session, "milestone-b", test_admin.id)
    for index, (issue_id, status) in enumerate(
        [
            ("issue-a", "open"),
            ("issue-b", "in_progress"),
            ("issue-c", "open"),
            ("issue-done", "closed"),
        ]
    ):
        await _add_issue(
            db_session,
            issue_id,
            test_admin.id,
            status=status,
            created_at=f"2026-01-0{index + 1}T00:00:00",
        )
        await _link_issue(db_session, "milestone-a", issue_id)
    await _link_issue(db_session, "milestone-b", "issue-a")
    await _link_issue(db_session, "milestone-b", "issue-c")
    await db_session.commit()

    async with AsyncClient(
        transport=_build_transport(db_session), base_url="http://test"
    ) as client:
        headers = await _login(client)
        other_before = await client.get("/api/v1/milestones/milestone-b/issues", headers=headers)
        to_front = await client.post(
            "/api/v1/milestones/milestone-a/issues/issue-c/reorder",
            json={"direction": "top"},
            headers=headers,
        )
        move_up = await client.post(
            "/api/v1/milestones/milestone-a/issues/issue-b/reorder",
            json={"direction": "up"},
            headers=headers,
        )
        move_down = await client.post(
            "/api/v1/milestones/milestone-a/issues/issue-c/reorder",
            json={"direction": "down"},
            headers=headers,
        )
        persisted = await client.get("/api/v1/milestones/milestone-a/issues", headers=headers)
        other_after = await client.get("/api/v1/milestones/milestone-b/issues", headers=headers)

    assert to_front.status_code == 200
    assert [row["id"] for row in to_front.json()] == ["issue-c", "issue-a", "issue-b", "issue-done"]
    assert [row["id"] for row in move_up.json()] == ["issue-c", "issue-b", "issue-a", "issue-done"]
    assert [row["id"] for row in move_down.json()] == [
        "issue-b",
        "issue-c",
        "issue-a",
        "issue-done",
    ]
    assert [row["id"] for row in persisted.json()] == [
        "issue-b",
        "issue-c",
        "issue-a",
        "issue-done",
    ]
    assert [row["schedule_order"] for row in persisted.json()] == [0, 1, 2, 3]
    assert [row["id"] for row in other_after.json()] == [row["id"] for row in other_before.json()]
    assert [row["schedule_order"] for row in other_after.json()] == [
        row["schedule_order"] for row in other_before.json()
    ]


@pytest.mark.asyncio
async def test_reorder_requires_issue_edit_permission(db_session, test_user, test_admin):
    await _add_milestone(db_session, "milestone-a", test_admin.id)
    await _add_issue(db_session, "issue-a", test_admin.id)
    await _link_issue(db_session, "milestone-a", "issue-a")
    await db_session.commit()

    async with AsyncClient(
        transport=_build_transport(db_session), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/milestones/milestone-a/issues/issue-a/reorder",
            json={"direction": "top"},
            headers=await _login(client, "testuser"),
        )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_reorder_rejects_issue_outside_milestone_and_bad_direction(
    db_session, test_user, test_admin
):
    await _add_milestone(db_session, "milestone-a", test_admin.id)
    await _add_issue(db_session, "issue-a", test_admin.id)
    await db_session.commit()

    async with AsyncClient(
        transport=_build_transport(db_session), base_url="http://test"
    ) as client:
        headers = await _login(client)
        missing_link = await client.post(
            "/api/v1/milestones/milestone-a/issues/issue-a/reorder",
            json={"direction": "top"},
            headers=headers,
        )
        bad_direction = await client.post(
            "/api/v1/milestones/milestone-a/issues/issue-a/reorder",
            json={"direction": "sideways"},
            headers=headers,
        )

    assert missing_link.status_code == 404
    assert bad_direction.status_code == 422


@pytest.mark.asyncio
async def test_new_membership_appends_without_resetting_existing_order(db_session, test_admin):
    await _add_milestone(db_session, "milestone-a", test_admin.id)
    async with AsyncClient(
        transport=_build_transport(db_session), base_url="http://test"
    ) as client:
        headers = await _login(client)
        await client.post(
            "/api/v1/issues",
            json={"title": "First", "milestone_ids": ["milestone-a"]},
            headers=headers,
        )
        second = await client.post(
            "/api/v1/issues",
            json={"title": "Second", "milestone_ids": ["milestone-a"]},
            headers=headers,
        )
        await client.post(
            f"/api/v1/milestones/milestone-a/issues/{second.json()['id']}/reorder",
            json={"direction": "top"},
            headers=headers,
        )
        third = await client.post("/api/v1/issues", json={"title": "Third"}, headers=headers)
        await client.put(
            f"/api/v1/issues/{third.json()['id']}",
            json={"milestone_ids": ["milestone-a"]},
            headers=headers,
        )
        rows = (await client.get("/api/v1/milestones/milestone-a/issues", headers=headers)).json()
    assert [row["title"] for row in rows] == ["Second", "First", "Third"]
    assert [row["schedule_order"] for row in rows] == [0, 1, 2]


@pytest.mark.asyncio
async def test_milestone_rows_expose_actual_issue_edit_permissions(
    db_session, test_user, test_admin
):
    from app.models.issue import issue_assignees

    await _add_milestone(db_session, "milestone-a", test_admin.id)
    for issue_id in ["bug-lead", "bug-member", "feature-owner"]:
        await _add_issue(db_session, issue_id, test_admin.id)
        await _link_issue(db_session, "milestone-a", issue_id)
        await db_session.execute(
            issue_assignees.insert().values(
                issue_id=issue_id,
                user_id=test_user.id,
                role="project_lead" if issue_id == "bug-lead" else "member",
            )
        )
    await db_session.commit()
    async with AsyncClient(
        transport=_build_transport(db_session), base_url="http://test"
    ) as client:
        rows = (
            await client.get(
                "/api/v1/milestones/milestone-a/issues", headers=await _login(client, "testuser")
            )
        ).json()
    assert {row["id"]: row["can_edit"] for row in rows} == {
        "bug-lead": True,
        "bug-member": False,
        "feature-owner": True,
    }
