from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from typing import Any


def stable_id(*parts: object) -> str:
    return hashlib.sha1(":".join(str(part) for part in parts).encode()).hexdigest()


@dataclass(frozen=True)
class TempoChange:
    beat: float
    microseconds_per_beat: int


@dataclass(frozen=True)
class TimeSignature:
    beat: float
    numerator: int
    denominator: int


@dataclass(frozen=True)
class ScoreNote:
    pitch: int
    onset_beat: float
    duration_beats: float
    hand: str
    channel: int


@dataclass(frozen=True)
class OnsetToken:
    position: float
    pitches: tuple[int, ...]
    left_pitches: tuple[int, ...] = ()
    right_pitches: tuple[int, ...] = ()
    melody_pitches: tuple[int, ...] = ()

    @property
    def bass(self) -> int:
        return min(self.pitches)

    @property
    def top(self) -> int:
        return max(self.pitches)


@dataclass
class ScoreWork:
    id: str
    source_file: str
    title: str
    page: int | None
    ticks_per_beat: int
    notes: list[ScoreNote]
    tokens: list[OnsetToken]
    melody_tokens: list[OnsetToken]
    tempo_map: list[TempoChange]
    time_signatures: list[TimeSignature]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PracticeStream:
    id: str
    session_id: str
    started_at: float
    ended_at: float
    tokens: list[OnsetToken]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MatchResult:
    id: str
    approach: str
    stream_id: str
    work_id: str
    title: str
    score_start_beat: float
    score_end_beat: float
    captured_start_time: float
    captured_end_time: float
    confidence: float
    aligned_note_count: int
    missed_note_count: int
    extra_note_count: int
    estimated_tempo_ratio: float | None
    evidence: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PassageProposal:
    id: str
    work_id: str
    title: str
    score_start_beat: float
    score_end_beat: float
    attempt_count: int
    confidence: float
    alternate_boundaries: list[dict[str, float]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)
