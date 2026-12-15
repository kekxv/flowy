"""Schedule reports use live milestone data with explicit scope and risk labels."""

import pytest
from httpx import AsyncClient

from tests.test_api_milestones import (
    _add_issue,
    _add_milestone,
    _build_transport,
    _link_issue,
    _login,
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "template,heading",
    [
        ("weekly_schedule", "周排期汇报"),
        ("milestone_delivery", "里程碑交付报告"),
        ("risk_register", "逾期与超支风险清单"),
    ],
)
async def test_report_templates_include_current_schedule_and_risks(
    db_session, test_admin, template, heading
):
    from app.models.tracking import TimeEntry

    await _add_milestone(db_session, "m", test_admin.id)
    await _add_issue(db_session, "bug-risk", test_admin.id, estimate=3600000)
    await _link_issue(db_session, "m", "bug-risk")
    await _add_issue(db_session, "feature-done", test_admin.id, status="resolved", estimate=7200000)
    await _link_issue(db_session, "m", "feature-done")
    db_session.add(
        TimeEntry(id="tracked", user_id=test_admin.id, issue_id="bug-risk", duration_ms=5400000)
    )
    await db_session.commit()
    async with AsyncClient(
        transport=_build_transport(db_session), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/milestones/m/reports/generate",
            headers=await _login(client),
            json={
                "template_key": template,
                "start_date": "2026-06-01",
                "end_date": "2026-06-30",
                "language": "zh",
            },
        )
    assert response.status_code == 200
    report = response.json()
    assert heading in report["title"]
    assert "bug-risk" in report["content"]
    assert "2026-06-01" in report["content"] and "2026-06-30" in report["content"]
    assert "50%" in report["content"]
    assert "1.5h" in report["content"]
    assert "0.5h" in report["content"]
    assert "生成时间" in report["content"]
    assert "累计" in report["content"]


@pytest.mark.asyncio
async def test_report_filters_overlap_and_lists_unscheduled_separately(db_session, test_admin):
    from app.models.issue import Issue

    await _add_milestone(db_session, "m", test_admin.id)
    for issue_id, start, due in [
        ("boundary", "2026-06-30", "2026-07-01"),
        ("outside", "2026-07-01", "2026-07-03"),
        ("unscheduled", None, None),
    ]:
        db_session.add(
            Issue(
                id=issue_id,
                title=issue_id,
                reporter_id=test_admin.id,
                start_date=start,
                due_date=due,
            )
        )
        await db_session.flush()
        await _link_issue(db_session, "m", issue_id)
    await db_session.commit()
    async with AsyncClient(
        transport=_build_transport(db_session), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/milestones/m/reports/generate",
            headers=await _login(client),
            json={
                "template_key": "weekly_schedule",
                "start_date": "2026-06-01",
                "end_date": "2026-06-30",
                "language": "en",
            },
        )
    assert response.status_code == 200
    content = response.json()["content"]
    assert "Weekly schedule report" in content and "Unscheduled" in content
    assert "boundary" in content and "unscheduled" in content
    assert "outside" not in content


@pytest.mark.asyncio
async def test_empty_report_validation_and_authentication(db_session, test_admin):
    await _add_milestone(db_session, "empty", test_admin.id)
    async with AsyncClient(
        transport=_build_transport(db_session), base_url="http://test"
    ) as client:
        payload = {
            "template_key": "risk_register",
            "start_date": "2026-06-01",
            "end_date": "2026-06-30",
            "language": "zh",
        }
        unauthenticated = await client.post(
            "/api/v1/milestones/empty/reports/generate", json=payload
        )
        headers = await _login(client)
        empty = await client.post(
            "/api/v1/milestones/empty/reports/generate", json=payload, headers=headers
        )
        invalid = await client.post(
            "/api/v1/milestones/empty/reports/generate",
            json={**payload, "end_date": "2026-05-01"},
            headers=headers,
        )
        missing = await client.post(
            "/api/v1/milestones/missing/reports/generate", json=payload, headers=headers
        )
    assert unauthenticated.status_code == 401
    assert empty.status_code == 200 and "暂无" in empty.json()["content"]
    assert invalid.status_code == 422
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_automatic_report_includes_collaborators_without_double_counting(
    db_session, test_admin, test_user
):
    from app.models.issue import issue_assignees

    await _add_milestone(db_session, "team", test_admin.id)
    await _add_issue(db_session, "feature-shared", test_admin.id, estimate=3600000)
    await _link_issue(db_session, "team", "feature-shared")
    for user_id, role in [(test_user.id, "tester"), (test_admin.id, "project_lead")]:
        await db_session.execute(
            issue_assignees.insert().values(issue_id="feature-shared", user_id=user_id, role=role)
        )
    await db_session.commit()
    async with AsyncClient(
        transport=_build_transport(db_session), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/milestones/team/reports/generate",
            headers=await _login(client),
            json={
                "template_key": "weekly_schedule",
                "start_date": "2026-06-01",
                "end_date": "2026-06-30",
                "language": "zh",
            },
        )
    assert response.status_code == 200
    content = response.json()["content"]
    assert "参与人" in content
    assert (test_user.display_name or test_user.username) in content
    assert (test_admin.display_name or test_admin.username) in content
    assert "预估工时: 1.0h" in content
    assert "任务: 1;" in content
