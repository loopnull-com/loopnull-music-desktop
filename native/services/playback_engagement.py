from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from native.domain.media_identity import TrackRef
from native.domain.playback import PlaybackState

UNKNOWN_DURATION_THRESHOLD_MS: Final = 30_000
MAX_KNOWN_DURATION_THRESHOLD_MS: Final = 30_000
MIN_HALF_DURATION_THRESHOLD_MS: Final = 1_000
TRACKER_TICK_INTERVAL_MS: Final = 1_000
MAX_ACCUMULATION_STEP_MS: Final = 5_000

EngagementCallback = Callable[[TrackRef], bool]
MonotonicClock = Callable[[], float]


def playback_count_threshold_ms(duration_ms: int) -> int:
    """Return the frozen 25.9B play-count threshold."""

    if type(duration_ms) is not int:
        raise TypeError("duration_ms must be an integer and not bool")
    if duration_ms <= 0:
        return UNKNOWN_DURATION_THRESHOLD_MS
    half_duration = math.ceil(duration_ms / 2)
    return min(
        MAX_KNOWN_DURATION_THRESHOLD_MS,
        duration_ms,
        max(MIN_HALF_DURATION_THRESHOLD_MS, half_duration),
    )


@dataclass(slots=True)
class _GenerationState:
    media_generation: int
    track_ref: TrackRef
    duration_ms: int
    threshold_ms: int
    entered_playing: bool = False
    recent_recorded: bool = False
    play_count_recorded: bool = False
    accumulated_ms: float = 0.0
    playing_since: float | None = None


class PlaybackEngagementTracker:
    """Qt-free per-generation playback engagement state machine."""

    def __init__(
        self,
        *,
        on_playback_started: EngagementCallback,
        on_play_count: EngagementCallback,
        monotonic_clock: MonotonicClock = time.monotonic,
        max_accumulation_step_ms: int = MAX_ACCUMULATION_STEP_MS,
    ) -> None:
        if not callable(on_playback_started):
            raise TypeError("on_playback_started must be callable")
        if not callable(on_play_count):
            raise TypeError("on_play_count must be callable")
        if not callable(monotonic_clock):
            raise TypeError("monotonic_clock must be callable")
        if (
            type(max_accumulation_step_ms) is not int
            or max_accumulation_step_ms <= 0
        ):
            raise ValueError(
                "max_accumulation_step_ms must be a positive integer"
            )
        self._on_playback_started = on_playback_started
        self._on_play_count = on_play_count
        self._clock = monotonic_clock
        self._max_step_ms = max_accumulation_step_ms
        self._state: _GenerationState | None = None

    @property
    def media_generation(self) -> int | None:
        return None if self._state is None else self._state.media_generation

    @property
    def track_ref(self) -> TrackRef | None:
        return None if self._state is None else self._state.track_ref

    @property
    def entered_playing(self) -> bool:
        return self._state is not None and self._state.entered_playing

    @property
    def recent_recorded(self) -> bool:
        return self._state is not None and self._state.recent_recorded

    @property
    def play_count_recorded(self) -> bool:
        return self._state is not None and self._state.play_count_recorded

    @property
    def accumulated_ms(self) -> float:
        return 0.0 if self._state is None else self._state.accumulated_ms

    @property
    def threshold_ms(self) -> int | None:
        return None if self._state is None else self._state.threshold_ms

    @property
    def is_timing(self) -> bool:
        return (
            self._state is not None
            and self._state.playing_since is not None
            and not self._state.play_count_recorded
        )

    def replace_media(
        self,
        media_generation: int,
        track_ref: TrackRef | None,
        duration_ms: int = 0,
    ) -> bool:
        self._validate_generation(media_generation)
        self._validate_duration(duration_ms)
        if track_ref is not None and not isinstance(track_ref, TrackRef):
            raise TypeError("track_ref must be TrackRef or None")

        state = self._state
        if (
            state is not None
            and state.media_generation == media_generation
            and state.track_ref == track_ref
        ):
            self.duration_changed(media_generation, duration_ms)
            return False

        if state is not None:
            self._settle(state)
        self._state = None
        if track_ref is not None:
            self._state = _GenerationState(
                media_generation=media_generation,
                track_ref=track_ref,
                duration_ms=duration_ms,
                threshold_ms=playback_count_threshold_ms(duration_ms),
            )
        return True

    def duration_changed(self, media_generation: int, duration_ms: int) -> bool:
        self._validate_generation(media_generation)
        self._validate_duration(duration_ms)
        state = self._matching_state(media_generation)
        if state is None:
            return False
        self._accumulate(state)
        state.duration_ms = duration_ms
        state.threshold_ms = playback_count_threshold_ms(duration_ms)
        self._maybe_record_count(state)
        return True

    def playback_state_changed(
        self,
        media_generation: int,
        playback_state: PlaybackState,
    ) -> bool:
        self._validate_generation(media_generation)
        if not isinstance(playback_state, PlaybackState):
            raise TypeError("playback_state must be PlaybackState")
        state = self._matching_state(media_generation)
        if state is None:
            return False

        if playback_state is PlaybackState.PLAYING:
            state.entered_playing = True
            if not state.recent_recorded:
                if state.track_ref.is_session_scoped:
                    state.recent_recorded = True
                else:
                    state.recent_recorded = bool(
                        self._on_playback_started(state.track_ref)
                    )
            if state.playing_since is None and not state.play_count_recorded:
                state.playing_since = self._now()
            return True

        self._settle(state)
        return True

    def tick(self, media_generation: int) -> bool:
        self._validate_generation(media_generation)
        state = self._matching_state(media_generation)
        if state is None or state.playing_since is None:
            return False
        self._settle(state, continue_timing=True)
        return True

    def media_ended(
        self,
        media_generation: int,
        track_ref: TrackRef,
    ) -> bool:
        self._validate_generation(media_generation)
        if not isinstance(track_ref, TrackRef):
            raise TypeError("track_ref must be TrackRef")
        state = self._matching_state(media_generation)
        if state is None or state.track_ref != track_ref:
            return False
        self._settle(state)
        return True

    def playback_error(self, media_generation: int) -> bool:
        self._validate_generation(media_generation)
        state = self._matching_state(media_generation)
        if state is None:
            return False
        self._settle(state)
        return True

    def _settle(
        self,
        state: _GenerationState,
        *,
        continue_timing: bool = False,
    ) -> None:
        self._accumulate(state)
        self._maybe_record_count(state)
        if (
            continue_timing
            and not state.play_count_recorded
            and state.playing_since is not None
        ):
            return
        state.playing_since = None

    def _accumulate(self, state: _GenerationState) -> None:
        started = state.playing_since
        if started is None or state.play_count_recorded:
            return
        now = self._now()
        elapsed_ms = max(0.0, (now - started) * 1_000.0)
        state.accumulated_ms += min(elapsed_ms, self._max_step_ms)
        state.playing_since = now

    def _maybe_record_count(self, state: _GenerationState) -> None:
        if (
            state.play_count_recorded
            or state.track_ref.is_session_scoped
            or not state.recent_recorded
            or state.accumulated_ms < state.threshold_ms
        ):
            return
        state.play_count_recorded = bool(self._on_play_count(state.track_ref))
        if state.play_count_recorded:
            state.playing_since = None

    def _matching_state(
        self,
        media_generation: int,
    ) -> _GenerationState | None:
        state = self._state
        if state is None or state.media_generation != media_generation:
            return None
        return state

    def _now(self) -> float:
        value = self._clock()
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError("monotonic_clock must return a finite number")
        result = float(value)
        if not math.isfinite(result):
            raise ValueError("monotonic_clock must return a finite number")
        return result

    @staticmethod
    def _validate_generation(media_generation: int) -> None:
        if type(media_generation) is not int or media_generation < 0:
            raise ValueError("media_generation must be a non-negative integer")

    @staticmethod
    def _validate_duration(duration_ms: int) -> None:
        if type(duration_ms) is not int or duration_ms < 0:
            raise ValueError("duration_ms must be a non-negative integer")
