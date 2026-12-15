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


@pytest.mark.asyncio
async def test_schedule_pages_filter_people_without_duplicating_shared_tasks(
    db_session, test_user, test_admin
):
    from app.models.issue import issue_assignees

    await _add_milestone(db_session, "team", test_admin.id)
    for index in range(55):
        issue_id = f"task-{index:02}"
        await _add_issue(db_session, issue_id, test_admin.id)
        await _link_issue(db_session, "team", issue_id)
    for user_id, role in [
        (test_user.id, "backend_dev"),
        (test_user.id, "tester"),
        (test_admin.id, "project_lead"),
    ]:
        await db_session.execute(
            issue_assignees.insert().values(issue_id="task-00", user_id=user_id, role=role)
        )
    await db_session.commit()
    async with AsyncClient(
        transport=_build_transport(db_session), base_url="http://test"
    ) as client:
        headers = await _login(client)
        first = await client.get("/api/v1/milestones/team/schedule", headers=headers)
        second = await client.get("/api/v1/milestones/team/schedule?page=2", headers=headers)
        person = await client.get(
            f"/api/v1/milestones/team/schedule?assignee_id={test_user.id}", headers=headers
        )
        search = await client.get("/api/v1/milestones/team/schedule?q=task-54", headers=headers)
        unassigned = await client.get(
            "/api/v1/milestones/team/schedule?assignee_id=unassigned", headers=headers
        )
        empty = await client.get(
            "/api/v1/milestones/team/schedule?issue_type=feature", headers=headers
        )
    assert first.status_code == 200
    data = first.json()
    assert data["meta"]["total"] == 55
    assert len(data["items"]) == 50
    assert len(second.json()["items"]) == 5
    assert data["items"][0]["can_move_up"] is False
    assert data["items"][-1]["can_move_down"] is True
    assert second.json()["items"][-1]["can_move_down"] is False
    assert person.json()["meta"]["total"] == 1
    assert len(person.json()["items"][0]["assignees"]) == 2
    member = next(p for p in data["participants"] if p["id"] == test_user.id)
    assert member["task_count"] == 1
    assert set(member["roles"]) == {"backend_dev", "tester"}
    assert [i["id"] for i in search.json()["items"]] == ["task-54"]
    assert unassigned.json()["meta"]["total"] == 54
    assert empty.json()["meta"]["total"] == 0


@pytest.mark.asyncio
async def test_schedule_validation_and_compact_reorder(db_session, test_admin):
    await _add_milestone(db_session, "team", test_admin.id)
    for issue_id, status in [("done", "closed"), ("active", "open")]:
        await _add_issue(db_session, issue_id, test_admin.id, status=status)
        await _link_issue(db_session, "team", issue_id)
    await db_session.commit()
    async with AsyncClient(
        transport=_build_transport(db_session), base_url="http://test"
    ) as client:
        headers = await _login(client)
        active = await client.get(
            "/api/v1/milestones/team/schedule?status_scope=active", headers=headers
        )
        all_rows = await client.get(
            "/api/v1/milestones/team/schedule?status_scope=all", headers=headers
        )
        bad = await client.get("/api/v1/milestones/team/schedule?page_size=1000", headers=headers)
        missing = await client.get("/api/v1/milestones/missing/schedule", headers=headers)
        moved = await client.post(
            "/api/v1/milestones/team/issues/active/reorder?return_rows=false",
            json={"direction": "top"},
            headers=headers,
        )
    assert active.status_code == 200
    assert [i["id"] for i in active.json()["items"]] == ["active"]
    assert [i["id"] for i in all_rows.json()["items"]] == ["active", "done"]
    assert bad.status_code == 422
    assert missing.status_code == 404
    assert moved.json() == {"ok": True}


@pytest.mark.asyncio
async def test_concurrent_queue_moves_preserve_both_users_changes(tmp_path, test_admin):
    import asyncio

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.database import Base, get_db
    from app.models.user import User

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'team.db'}")
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with session_factory() as session:
        session.add(
            User(
                id=test_admin.id,
                username="admin",
                email="admin@example.com",
                password_hash=test_admin.password_hash,
                role="admin",
            )
        )
        await session.flush()
        await _add_milestone(session, "team", test_admin.id)
        for issue_id in ["a", "b", "c"]:
            await _add_issue(session, issue_id, test_admin.id)
            await _link_issue(session, "team", issue_id)
        await session.commit()

    async def independent_session():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = independent_session
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            headers = await _login(client)
            responses = await asyncio.gather(
                *[
                    client.post(
                        f"/api/v1/milestones/team/issues/{issue_id}/reorder?return_rows=false",
                        json={"direction": "top"},
                        headers=headers,
                    )
                    for issue_id in ["b", "c"]
                ]
            )
            assert [response.status_code for response in responses] == [200, 200]
            result = await client.get("/api/v1/milestones/team/schedule", headers=headers)
        rows = result.json()["items"]
        assert [row["id"] for row in rows] in [["b", "c", "a"], ["c", "b", "a"]]
        assert [row["schedule_order"] for row in rows] == [0, 1, 2]
    finally:
        app.dependency_overrides.pop(get_db, None)
        await engine.dispose()
