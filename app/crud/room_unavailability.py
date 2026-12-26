"""Operations for staff-created inventory blocks."""

import uuid
from datetime import date

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.booking import Booking, BookingStatus
from ..models.room import Room
from ..models.room_unavailability import RoomUnavailability
from ..schemas.room_unavailability import RoomUnavailableDatesRead, UnavailablePeriodRead


async def ensure_room_capacity(
    session: AsyncSession,
    room: Room,
    check_in_date: date,
    check_out_date: date,
    quantity: int = 1,
) -> None:
    """Reject an allocation that would exceed inventory on any night."""
    bookings_result = await session.execute(
        select(Booking).where(
            Booking.room_id == room.id,
            Booking.status.notin_([BookingStatus.CANCELLED, BookingStatus.COMPLETED, BookingStatus.NO_SHOW]),
            Booking.check_in < check_out_date,
            Booking.check_out > check_in_date,
        )
    )
    blocks_result = await session.execute(
        select(RoomUnavailability).where(
            RoomUnavailability.room_id == room.id,
            RoomUnavailability.check_in_date < check_out_date,
            RoomUnavailability.check_out_date > check_in_date,
        )
    )

    occupied_intervals = [
        (booking.check_in.date(), booking.check_out.date(), 1)
        for booking in bookings_result.scalars().all()
        if booking.check_in is not None and booking.check_out is not None
    ]
    occupied_intervals.extend(
        (block.check_in_date, block.check_out_date, block.quantity)
        for block in blocks_result.scalars().all()
    )

    boundaries = {check_in_date, check_out_date}
    for start, end, _ in occupied_intervals:
        boundaries.add(max(start, check_in_date))
        boundaries.add(min(end, check_out_date))
    ordered_boundaries = sorted(boundaries)
    max_occupied = 0
    for segment_start, segment_end in zip(ordered_boundaries, ordered_boundaries[1:]):
        if segment_start >= segment_end:
            continue
        occupied = sum(
            units
            for start, end, units in occupied_intervals
            if start < segment_end and end > segment_start
        )
        max_occupied = max(max_occupied, occupied)

    inventory = max(int(room.inventory or 1), 1)
    if max_occupied + quantity > inventory:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Not enough room units are available for the selected dates.",
        )


async def create_room_unavailability(
    session: AsyncSession,
    room_id: uuid.UUID,
    created_by: uuid.UUID,
    check_in_date: date,
    check_out_date: date,
    quantity: int,
) -> RoomUnavailability:
    """Lock the room, validate capacity, and store the walk-in allocation."""
    result = await session.execute(select(Room).where(Room.id == room_id).with_for_update())
    room = result.scalar_one_or_none()
    if room is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Room not found")

    await ensure_room_capacity(session, room, check_in_date, check_out_date, quantity)
    block = RoomUnavailability(
        room_id=room_id,
        created_by=created_by,
        check_in_date=check_in_date,
        check_out_date=check_out_date,
        quantity=quantity,
    )
    session.add(block)
    await session.commit()
    await session.refresh(block)
    return block


async def list_room_unavailabilities(session: AsyncSession, room_id: uuid.UUID) -> list[RoomUnavailability]:
    result = await session.execute(
        select(RoomUnavailability)
        .where(RoomUnavailability.room_id == room_id)
        .order_by(RoomUnavailability.check_in_date, RoomUnavailability.created_at)
    )
    return list(result.scalars().all())


async def delete_room_unavailability(
    session: AsyncSession, room_id: uuid.UUID, block_id: uuid.UUID
) -> None:
    result = await session.execute(
        select(RoomUnavailability)
        .where(RoomUnavailability.id == block_id, RoomUnavailability.room_id == room_id)
        .with_for_update()
    )
    block = result.scalar_one_or_none()
    if block is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unavailable room block not found")
    await session.delete(block)
    await session.commit()


async def get_room_unavailable_dates(
    session: AsyncSession, room: Room
) -> RoomUnavailableDatesRead:
    """Return date ranges when every physical unit is occupied.

    Booking and staff-block intervals use half-open ranges: checkout dates are
    excluded. Adjacent sold-out intervals are merged for simple calendar use.
    """
    bookings_result = await session.execute(
        select(Booking).where(
            Booking.room_id == room.id,
            Booking.status.notin_([BookingStatus.CANCELLED, BookingStatus.COMPLETED, BookingStatus.NO_SHOW]),
            Booking.check_in.is_not(None),
            Booking.check_out.is_not(None),
        )
    )
    blocks_result = await session.execute(
        select(RoomUnavailability).where(RoomUnavailability.room_id == room.id)
    )

    events: dict[date, int] = {}

    def add_interval(start: date, end: date, quantity: int) -> None:
        events[start] = events.get(start, 0) + quantity
        events[end] = events.get(end, 0) - quantity

    for booking in bookings_result.scalars().all():
        if booking.check_in is not None and booking.check_out is not None:
            add_interval(booking.check_in.date(), booking.check_out.date(), 1)
    for block in blocks_result.scalars().all():
        add_interval(block.check_in_date, block.check_out_date, block.quantity)

    boundaries = sorted(events)
    inventory = max(int(room.inventory or 1), 1)
    occupied_units = 0
    periods: list[UnavailablePeriodRead] = []
    for index, boundary in enumerate(boundaries[:-1]):
        occupied_units += events[boundary]
        next_boundary = boundaries[index + 1]
        if occupied_units < inventory or boundary >= next_boundary:
            continue
        if periods and periods[-1].check_out_date == boundary:
            periods[-1].check_out_date = next_boundary
        else:
            periods.append(
                UnavailablePeriodRead(
                    check_in_date=boundary,
                    check_out_date=next_boundary,
                )
            )

    return RoomUnavailableDatesRead(room_id=room.id, unavailable_periods=periods)