import asyncio
import uuid
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.crud.room_unavailability import ensure_room_capacity
from app.models.booking import BookingStatus
from app.schemas.room_unavailability import RoomUnavailabilityCreate


def _query_result(rows):
    result = MagicMock()
    result.scalars.return_value.all.return_value = rows
    return result


def test_room_unavailability_schema_requires_positive_date_range_and_quantity():
    request = RoomUnavailabilityCreate(
        check_in_date=date(2027, 1, 10),
        check_out_date=date(2027, 1, 12),
        quantity=2,
    )
    assert request.quantity == 2

    with pytest.raises(ValueError):
        RoomUnavailabilityCreate(
            check_in_date=date(2027, 1, 12),
            check_out_date=date(2027, 1, 12),
        )
    with pytest.raises(ValueError):
        RoomUnavailabilityCreate(
            check_in_date=date(2027, 1, 10),
            check_out_date=date(2027, 1, 12),
            quantity=0,
        )


def test_walk_in_blocks_count_against_room_inventory():
    async def run():
        room = SimpleNamespace(id=uuid.uuid4(), inventory=2)
        block = SimpleNamespace(
            check_in_date=date(2027, 1, 10),
            check_out_date=date(2027, 1, 13),
            quantity=1,
        )
        session = AsyncMock()
        session.execute.side_effect = [_query_result([]), _query_result([block])]

        # The second physical unit remains available for the same dates.
        await ensure_room_capacity(
            session, room, date(2027, 1, 11), date(2027, 1, 12), quantity=1
        )

        session.execute.side_effect = [_query_result([]), _query_result([block])]
        with pytest.raises(HTTPException) as error:
            await ensure_room_capacity(
                session, room, date(2027, 1, 11), date(2027, 1, 12), quantity=2
            )
        assert error.value.status_code == 409

    asyncio.run(run())


def test_capacity_uses_peak_nightly_occupancy_not_all_overlapping_records():
    async def run():
        room = SimpleNamespace(id=uuid.uuid4(), inventory=2)
        first = SimpleNamespace(
            check_in=datetime(2027, 1, 10, tzinfo=timezone.utc),
            check_out=datetime(2027, 1, 12, tzinfo=timezone.utc),
            status=BookingStatus.CONFIRMED,
        )
        second = SimpleNamespace(
            check_in=datetime(2027, 1, 12, tzinfo=timezone.utc),
            check_out=datetime(2027, 1, 14, tzinfo=timezone.utc),
            status=BookingStatus.CONFIRMED,
        )
        session = AsyncMock()
        session.execute.side_effect = [_query_result([first, second]), _query_result([])]

        # Existing stays overlap the requested period, but not each other.
        await ensure_room_capacity(
            session, room, date(2027, 1, 10), date(2027, 1, 14), quantity=1
        )

    asyncio.run(run())