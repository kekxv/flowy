from typing import Literal

from pydantic import BaseModel, field_validator, model_validator

from app.schemas.issue import validate_schedule_date


class ScheduleReportRequest(BaseModel):
    template_key: Literal["weekly_schedule", "milestone_delivery", "risk_register"]
    start_date: str
    end_date: str
    language: Literal["zh", "en"]

    @field_validator("start_date", "end_date")
    @classmethod
    def valid_date(cls, value: str) -> str:
        return validate_schedule_date(value)

    @model_validator(mode="after")
    def valid_range(self):
        if self.end_date < self.start_date:
            raise ValueError("end_date cannot be earlier than start_date")
        return self
