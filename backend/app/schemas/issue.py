from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.auth import UserResponse


def validate_schedule_date(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("Dates must use YYYY-MM-DD and be valid calendar dates") from exc
    if parsed.strftime("%Y-%m-%d") != value:
        raise ValueError("Dates must use YYYY-MM-DD and be valid calendar dates")
    return value


def validate_schedule_range(start_date: str | None, due_date: str | None) -> None:
    if start_date is not None and due_date is not None and due_date < start_date:
        raise ValueError("Due date cannot be earlier than start date")


class LabelResponse(BaseModel):
    id: str
    name: str
    color: str
    description: str
    created_at: str

    model_config = {"from_attributes": True}


class LabelCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    color: str = Field(default="#808080", pattern=r"^#[0-9a-fA-F]{6}$")
    description: str = Field(default="", max_length=256)


class LabelUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    description: str | None = Field(default=None, max_length=256)


class CommentResponse(BaseModel):
    id: str
    issue_id: str
    author: UserResponse
    body: str
    created_at: str
    updated_at: str

    model_config = {"from_attributes": True}


class CommentCreate(BaseModel):
    body: str = Field(min_length=1)


class CommentUpdate(BaseModel):
    body: str = Field(min_length=1)


class ExternalLinkResponse(BaseModel):
    id: str
    issue_id: str
    connection_id: str
    external_id: str
    external_url: str
    external_repo: str
    title: str | None
    status: str | None
    last_synced_at: str | None
    created_at: str

    model_config = {"from_attributes": True}


class AssigneeResponse(BaseModel):
    id: str
    username: str
    email: str = ""
    display_name: str = ""
    role: str = "member"
    avatar_url: str = ""


class IssueResponse(BaseModel):
    id: str
    title: str
    description: str
    status: str
    priority: str
    reporter: UserResponse
    assignees: list[AssigneeResponse] = []
    milestone_ids: list[str] = []
    labels: list[LabelResponse] = []
    created_at: str
    updated_at: str
    closed_at: str | None
    start_date: str | None = None
    due_date: str | None = None
    time_estimate_ms: int = 0

    model_config = {"from_attributes": True}


class IssueDetailResponse(IssueResponse):
    comments: list[CommentResponse] = []
    external_links: list[ExternalLinkResponse] = []


class AssigneeInput(BaseModel):
    user_id: str
    role: str = Field(
        default="member",
        pattern=r"^(project_lead|backend|backend_dev|frontend_dev|tester|ui_designer|devops|clerk|member)$",
    )


class IssueCreate(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    description: str = Field(default="")
    issue_type: str = Field(default="bug", pattern=r"^(bug|feature)$")
    priority: str = Field(default="medium", pattern=r"^(critical|high|medium|low|trivial)$")
    assignees: list[AssigneeInput] = Field(default_factory=list)
    label_ids: list[str] = Field(default_factory=list)
    milestone_ids: list[str] = Field(default_factory=list)
    start_date: str | None = None
    due_date: str | None = None
    time_estimate_ms: int = Field(default=0, ge=0)

    @field_validator("start_date", "due_date")
    @classmethod
    def validate_dates(cls, value: str | None) -> str | None:
        return validate_schedule_date(value)

    @model_validator(mode="after")
    def validate_date_range(self):
        validate_schedule_range(self.start_date, self.due_date)
        return self


class IssueUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    description: str | None = None
    issue_type: str | None = Field(default=None, pattern=r"^(bug|feature)$")
    status: str | None = Field(
        default=None,
        pattern=r"^(open|in_progress|resolved|closed|cancelled|proposed|accepted|rejected)$",
    )
    priority: str | None = Field(default=None, pattern=r"^(critical|high|medium|low|trivial)$")
    assignees: list[AssigneeInput] | None = None
    label_ids: list[str] | None = None
    milestone_ids: list[str] | None = None
    start_date: str | None = None
    due_date: str | None = None
    time_estimate_ms: int | None = Field(default=None, ge=0)

    @field_validator("start_date", "due_date")
    @classmethod
    def validate_dates(cls, value: str | None) -> str | None:
        return validate_schedule_date(value)

    @model_validator(mode="after")
    def validate_date_range(self):
        validate_schedule_range(self.start_date, self.due_date)
        return self


class IssueFilter:
    def __init__(
        self,
        status: str | None = None,
        priority: str | None = None,
        assignee_id: str | None = None,
        reporter_id: str | None = None,
        label_id: str | None = None,
        q: str | None = None,
        issue_type: str | None = None,
        unassigned: bool = False,
        overdue: bool = False,
    ):
        self.statuses = status.split(",") if status else None
        self.priorities = priority.split(",") if priority else None
        self.assignee_id = assignee_id
        self.reporter_id = reporter_id
        self.label_id = label_id
        self.q = q
        self.issue_type = issue_type
        self.unassigned = unassigned
        self.overdue = overdue


class CommentBodyCreate(BaseModel):
    body: str = Field(min_length=1)
    parent_id: str | None = None


class CommentBodyUpdate(BaseModel):
    body: str = Field(min_length=1)


class CommentStatusUpdate(BaseModel):
    status: str = Field(pattern=r"^(valid|invalid|outdated|duplicate|resolved)$")


class ExternalLinkCreate(BaseModel):
    connection_id: str
    external_repo: str
    external_id: str
    external_url: str
    title: str | None = None
    status: str | None = None
    link_type: str | None = None


class MilestoneCreate(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    description: str = Field(default="", max_length=2000)
    start_date: str | None = None
    due_date: str | None = None


class MilestoneUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=256)
    description: str | None = None
    start_date: str | None = None
    due_date: str | None = None
    status: str | None = Field(default=None, pattern=r"^(open|closed|published)$")
    owner_id: str | None = None
    status: str | None = None


class MilestoneIssueReorder(BaseModel):
    direction: Literal["up", "down", "top"]


class ScheduleTaskStart(BaseModel):
    replacement_ids: list[str] = Field(default_factory=list, max_length=100)
