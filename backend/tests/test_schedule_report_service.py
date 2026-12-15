from app.services.schedule_report_service import render_schedule_report


def _render(status: str, *, actual_ms: int = 3_600_000) -> str:
    report = render_schedule_report(
        milestone_name="Release",
        issues=[
            {
                "id": "legacy",
                "title": "Task",
                "issue_type": "bug",
                "status": status,
                "start_date": "2026-06-10",
                "due_date": "2026-06-20",
                "time_estimate_ms": 3_600_000,
                "actual_time_ms": actual_ms,
                "assignees": [],
            }
        ],
        template_key="weekly_schedule",
        start_date="2026-06-01",
        end_date="2026-06-30",
        language="en",
        generated_at="2026-06-15T09:00:00Z",
        today="2026-06-15",
    )
    return report["content"]


def test_unknown_historical_status_is_escaped_in_markdown_table():
    content = _render("**[legacy](javascript:alert(1))** | # heading <img src=x onerror=1>")

    assert r"\*\*\[legacy\]\(javascript:alert\(1\)\)\*\* \| \# heading \<img src=x onerror=1\>" in content
    assert "No overdue tasks or estimate overruns." in content


def test_actual_hours_equal_to_estimate_is_not_reported_as_overrun():
    content = _render("legacy_status")

    assert "1.0h | 1.0h" in content
    assert "No overdue tasks or estimate overruns." in content
    assert "Over estimate" not in content
