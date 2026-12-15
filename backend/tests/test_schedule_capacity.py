"""A person's in-progress task limit is global, including shared tasks."""

import pytest
from httpx import AsyncClient

from app.models.issue import issue_assignees
from tests.test_api_milestones import (
    _add_issue,
    _add_milestone,
    _build_transport,
    _link_issue,
    _login,
)


async def seed(db, admin, member):
    await _add_milestone(db, "team", admin.id)
    for issue_id in ["one", "two", "three", "incoming"]:
        await _add_issue(
            db, issue_id, admin.id, status="open" if issue_id == "incoming" else "in_progress"
        )
        await db.execute(
            issue_assignees.insert().values(issue_id=issue_id, user_id=member.id, role="member")
        )
    await _link_issue(db, "team", "incoming")
    await db.commit()


@pytest.mark.asyncio
async def test_full_capacity_requires_explicit_replacement_and_is_atomic(
    db_session, test_admin, test_user
):
    await seed(db_session, test_admin, test_user)
    async with AsyncClient(
        transport=_build_transport(db_session), base_url="http://test"
    ) as client:
        headers = await _login(client)
        endpoint = "/api/v1/milestones/team/issues/incoming/start"
        conflict = await client.post(endpoint, json={}, headers=headers)
        assert conflict.status_code == 409
        detail = conflict.json()["detail"]
        assert detail["code"] == "capacity_exceeded"
        assert detail["people"][0]["active_count"] == 3
        assert {i["id"] for i in detail["people"][0]["tasks"]} == {"one", "two", "three"}
        invalid = await client.post(
            endpoint, json={"replacement_ids": ["missing"]}, headers=headers
        )
        assert invalid.status_code == 422
        started = await client.post(endpoint, json={"replacement_ids": ["two"]}, headers=headers)
        assert started.status_code == 200
        for issue_id, status in [
            ("incoming", "in_progress"),
            ("two", "open"),
            ("one", "in_progress"),
        ]:
            row = await client.get("/api/v1/issues/" + issue_id, headers=headers)
            assert row.json()["status"] == status


@pytest.mark.asyncio
async def test_issue_status_and_assignment_updates_cannot_bypass_limit(
    db_session, test_admin, test_user
):
    await seed(db_session, test_admin, test_user)
    await _add_issue(db_session, "unassigned-active", test_admin.id, status="in_progress")
    await db_session.commit()
    async with AsyncClient(
        transport=_build_transport(db_session), base_url="http://test"
    ) as client:
        headers = await _login(client)
        status = await client.put(
            "/api/v1/issues/incoming", json={"status": "in_progress"}, headers=headers
        )
        assigned = await client.put(
            "/api/v1/issues/unassigned-active",
            json={"assignees": [{"user_id": test_user.id, "role": "member"}]},
            headers=headers,
        )
        assert status.status_code == 409
        assert assigned.status_code == 409
        assert (await client.get("/api/v1/issues/incoming", headers=headers)).json()[
            "status"
        ] == "open"


@pytest.mark.asyncio
async def test_shared_task_checks_each_person_and_deduplicates_roles(
    db_session, test_admin, test_user
):
    await seed(db_session, test_admin, test_user)
    await db_session.execute(
        issue_assignees.insert().values(issue_id="one", user_id=test_user.id, role="tester")
    )
    for issue_id in ["one", "two", "three", "incoming"]:
        await db_session.execute(
            issue_assignees.insert().values(issue_id=issue_id, user_id=test_admin.id, role="member")
        )
    await db_session.commit()
    async with AsyncClient(
        transport=_build_transport(db_session), base_url="http://test"
    ) as client:
        headers = await _login(client)
        started = await client.post(
            "/api/v1/milestones/team/issues/incoming/start",
            json={"replacement_ids": ["one"]},
            headers=headers,
        )
    assert started.status_code == 200


@pytest.mark.asyncio
async def test_capacity_change_requires_permissions_and_an_assignee(
    db_session, test_admin, test_user
):
    await seed(db_session, test_admin, test_user)
    await _add_issue(db_session, "no-person", test_admin.id)
    await _link_issue(db_session, "team", "no-person")
    await db_session.commit()
    async with AsyncClient(
        transport=_build_transport(db_session), base_url="http://test"
    ) as client:
        forbidden = await client.post(
            "/api/v1/milestones/team/issues/incoming/start",
            json={"replacement_ids": ["one"]},
            headers=await _login(client, "testuser"),
        )
        unassigned = await client.post(
            "/api/v1/milestones/team/issues/no-person/start", json={}, headers=await _login(client)
        )
    assert forbidden.status_code == 403
    assert unassigned.status_code == 422
