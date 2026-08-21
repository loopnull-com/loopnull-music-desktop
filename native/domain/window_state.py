from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final


UTC_TIMESTAMP_FORMAT: Final = "%Y-%m-%dT%H:%M:%S.%fZ"
WINDOW_STATE_INTEGER_LIMIT: Final = 1_000_000
SCREEN_NAME_MAX_LENGTH: Final = 255
LAST_VIEW_KEY_MAX_LENGTH: Final = 64
LAST_VIEW_KEY_PATTERN: Final = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
MINIMUM_VISIBLE_WIDTH: Final = 100
MINIMUM_VISIBLE_HEIGHT: Final = 40


def validate_last_view_key(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("last_view_key must be a string or None")
    if len(value) > LAST_VIEW_KEY_MAX_LENGTH or not LAST_VIEW_KEY_PATTERN.fullmatch(
        value
    ):
        raise ValueError("last_view_key must be a stable lowercase ASCII identifier")
    return value


def validate_screen_name(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("screen_name must be a string or None")
    if not value or len(value) > SCREEN_NAME_MAX_LENGTH:
        raise ValueError("screen_name must be non-empty and within its length limit")
    if any(ord(character) < 32 for character in value):
        raise ValueError("screen_name must not contain control characters")
    return value


def _validate_canonical_utc_timestamp(value: str) -> str:
    if not isinstance(value, str):
        raise TypeError("updated_at_utc must be a string")
    try:
        parsed = datetime.strptime(value, UTC_TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError as exc:
        raise ValueError("updated_at_utc is not a canonical UTC timestamp") from exc
    if parsed.strftime(UTC_TIMESTAMP_FORMAT) != value:
        raise ValueError("updated_at_utc is not a canonical UTC timestamp")
    return value


def _validate_state_integer(value: int, *, field: str, positive: bool) -> int:
    if type(value) is not int:
        raise TypeError(f"{field} must be an integer")
    if positive:
        if not 0 < value <= WINDOW_STATE_INTEGER_LIMIT:
            raise ValueError(f"{field} is outside the durable window-state range")
    elif abs(value) > WINDOW_STATE_INTEGER_LIMIT:
        raise ValueError(f"{field} is outside the durable window-state range")
    return value


@dataclass(frozen=True, slots=True)
class ApplicationWindowState:
    """Qt-free durable state for the application's one formal window."""

    normal_x: int
    normal_y: int
    normal_width: int
    normal_height: int
    is_maximized: bool
    screen_name: str | None
    last_view_key: str | None
    updated_at_utc: str

    def __post_init__(self) -> None:
        _validate_state_integer(self.normal_x, field="normal_x", positive=False)
        _validate_state_integer(self.normal_y, field="normal_y", positive=False)
        _validate_state_integer(
            self.normal_width,
            field="normal_width",
            positive=True,
        )
        _validate_state_integer(
            self.normal_height,
            field="normal_height",
            positive=True,
        )
        if type(self.is_maximized) is not bool:
            raise TypeError("is_maximized must be a bool")
        validate_screen_name(self.screen_name)
        validate_last_view_key(self.last_view_key)
        _validate_canonical_utc_timestamp(self.updated_at_utc)


@dataclass(frozen=True, slots=True)
class LogicalRect:
    """A Qt-independent rectangle expressed only in logical coordinates."""

    x: int
    y: int
    width: int
    height: int

    def __post_init__(self) -> None:
        if any(type(value) is not int for value in self.as_tuple()):
            raise TypeError("logical rectangle values must be integers")
        if self.width <= 0 or self.height <= 0:
            raise ValueError("logical rectangle size must be positive")

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    def as_tuple(self) -> tuple[int, int, int, int]:
        return self.x, self.y, self.width, self.height

    def intersection_area(self, other: LogicalRect) -> int:
        width = max(0, min(self.right, other.right) - max(self.x, other.x))
        height = max(0, min(self.bottom, other.bottom) - max(self.y, other.y))
        return width * height


@dataclass(frozen=True, slots=True)
class ScreenGeometry:
    name: str
    available: LogicalRect
    is_primary: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.name, str):
            raise TypeError("screen name must be a string")
        if not isinstance(self.available, LogicalRect):
            raise TypeError("available must be a LogicalRect")
        if type(self.is_primary) is not bool:
            raise TypeError("is_primary must be a bool")


@dataclass(frozen=True, slots=True)
class SafeWindowPlacement:
    geometry: LogicalRect
    screen_name: str | None


def constrain_window_geometry(
    saved: LogicalRect,
    screens: tuple[ScreenGeometry, ...],
    *,
    minimum_width: int,
    minimum_height: int,
    saved_screen_name: str | None = None,
    minimum_visible_width: int = MINIMUM_VISIBLE_WIDTH,
    minimum_visible_height: int = MINIMUM_VISIBLE_HEIGHT,
) -> SafeWindowPlacement | None:
    """Constrain saved logical coordinates to the current available screens."""

    if not isinstance(saved, LogicalRect):
        raise TypeError("saved must be a LogicalRect")
    if not isinstance(screens, tuple) or any(
        not isinstance(screen, ScreenGeometry) for screen in screens
    ):
        raise TypeError("screens must be a tuple of ScreenGeometry values")
    for field, value in (
        ("minimum_width", minimum_width),
        ("minimum_height", minimum_height),
        ("minimum_visible_width", minimum_visible_width),
        ("minimum_visible_height", minimum_visible_height),
    ):
        if type(value) is not int or value <= 0:
            raise ValueError(f"{field} must be a positive integer")
    if not screens:
        return None

    intersections = tuple(
        (saved.intersection_area(screen.available), index, screen)
        for index, screen in enumerate(screens)
    )
    named = tuple(
        item
        for item in intersections
        if saved_screen_name is not None
        and item[2].name == saved_screen_name
        and item[0]
        >= (
            min(minimum_visible_width, saved.width, item[2].available.width)
            * min(
                minimum_visible_height,
                saved.height,
                item[2].available.height,
            )
        )
    )
    if named:
        _, _, target = max(named, key=lambda item: (item[0], -item[1]))
    else:
        largest = max(intersections, key=lambda item: (item[0], -item[1]))
        if largest[0] > 0:
            target = largest[2]
        else:
            target = next(
                (screen for screen in screens if screen.is_primary),
                screens[0],
            )

    available = target.available
    maximum_width = max(minimum_width, available.width)
    maximum_height = max(minimum_height, available.height)
    width = min(max(saved.width, minimum_width), maximum_width)
    height = min(max(saved.height, minimum_height), maximum_height)
    intersects_target = saved.intersection_area(available) > 0

    if not intersects_target:
        x = available.x + (available.width - width) // 2
        y = available.y + (available.height - height) // 2
    else:
        x = _constrain_axis(
            saved.x,
            size=width,
            available_start=available.x,
            available_size=available.width,
            minimum_visible=minimum_visible_width,
        )
        y = _constrain_axis(
            saved.y,
            size=height,
            available_start=available.y,
            available_size=available.height,
            minimum_visible=minimum_visible_height,
        )

    return SafeWindowPlacement(
        geometry=LogicalRect(x=x, y=y, width=width, height=height),
        screen_name=target.name or None,
    )


def _constrain_axis(
    position: int,
    *,
    size: int,
    available_start: int,
    available_size: int,
    minimum_visible: int,
) -> int:
    if size <= available_size:
        minimum = available_start
        maximum = available_start + available_size - size
    else:
        visible = min(minimum_visible, size, available_size)
        minimum = available_start - size + visible
        maximum = available_start + available_size - visible
    return min(max(position, minimum), maximum)
