import asyncio
from datetime import date
from unittest.mock import AsyncMock, MagicMock

from fastapi import HTTPException

from app.models.room import Room
from app.schemas.room import RoomCreate, RoomResponse


def test_room_create_schema_accepts_inventory():
    room = RoomCreate(
        title="VVIP room",
        description="Large premium room",
        price_per_night=50000,
        inventory=3,
        images=["a.jpg", "b.jpg", "c.jpg"],
    )

    assert room.inventory == 3


def test_room_create_schema_rejects_zero_inventory():
    try:
        RoomCreate(
            title="VVIP room",
            description="Large premium room",
            price_per_night=50000,
            inventory=0,
            images=["a.jpg", "b.jpg", "c.jpg"],
        )
    except Exception:
        return
    raise AssertionError("Zero inventory should be rejected")
