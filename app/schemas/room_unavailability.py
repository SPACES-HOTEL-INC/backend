"""Schemas for staff-created room inventory blocks."""

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class RoomUnavailabilityCreate(BaseModel):
    check_in_date: date
    check_out_date: date
    quantity: int = Field(default=1, ge=1, description="Number of room units blocked")

    @model_validator(mode="after")
    def validate_date_range(self):
        if self.check_out_date <= self.check_in_date:
            raise ValueError("check_out_date must be after check_in_date")
        return self


class RoomUnavailabilityRead(BaseModel):
    id: uuid.UUID
    room_id: uuid.UUID
    created_by: uuid.UUID
    check_in_date: date
    check_out_date: date
    quantity: int
    status: Literal["booked"] = "booked"
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class UnavailablePeriodRead(BaseModel):
    """A sold-out half-open date range; checkout date is not included."""

    check_in_date: date
    check_out_date: date


class RoomUnavailableDatesRead(BaseModel):
    room_id: uuid.UUID
    unavailable_periods: list[UnavailablePeriodRead]