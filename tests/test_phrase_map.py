from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import mido

from src.phrase_map.importer import import_midi, import_reference_directory
from src.phrase_map.matching import (
    landmark_seed_and_extend,
    subsequence_dtw,
    weighted_local_alignment,
)
from src.phrase_map.models import (
    MatchResult,
    OnsetToken,
    PracticeStream,
    ScoreWork,
    TempoChange,
    TimeSignature,
    stable_id,
)
from src.phrase_map.passages import propose_passages
from src.phrase_map.practice import load_practice_streams
from src.phrase_map.review import write_review_page


def write_midi(path: Path) -> None:
    midi = mido.MidiFile(type=0, ticks_per_beat=480)
    track = mido.MidiTrack()
    midi.tracks.append(track)
    track.extend(
        [
            mido.MetaMessage("track_name", name="p042 Test\x96 Title", time=0),
            mido.MetaMessage("time_signature", numerator=3, denominator=4, time=0),
            mido.MetaMessage("set_tempo", tempo=600_000, time=0),
            mido.Message("note_on", channel=1, note=30, velocity=70, time=0),  # ignored
            mido.Message("note_on", channel=2, note=48, velocity=70, time=0),  # left
            mido.Message("note_on", channel=3, note=60, velocity=70, time=0),  # right chord
            mido.Message("note_on", channel=3, note=64, velocity=70, time=0),
            mido.Message("note_on", channel=4, note=72, velocity=70, time=0),  # melody evidence
            mido.Message("note_off", channel=2, note=48, velocity=0, time=480),
            mido.Message("note_off", channel=3, note=60, velocity=0, time=0),
            mido.Message("note_off", channel=3, note=64, velocity=0, time=0),
            mido.Message("note_off", channel=4, note=72, velocity=0, time=0),
            mido.Message("note_on", channel=2, note=50, velocity=70, time=480),  # one-beat rest
            mido.MetaMessage("set_tempo", tempo=500_000, time=0),
            mido.Message("note_off", channel=2, note=50, velocity=0, time=240),
            mido.MetaMessage("end_of_track", time=0),
        ]
    )
    midi.save(path)


def tokens(pitches: list[int], positions: list[float] | None = None) -> list[OnsetToken]:
    positions = positions or [float(index) for index in range(len(pitches))]
    return [OnsetToken(position, (pitch,)) for position, pitch in zip(positions, pitches)]


def work(name: str, pitches: list[int]) -> ScoreWork:
    return ScoreWork(
        id=stable_id("work", name), source_file=f"{name}.mid", title=name, page=1,
        ticks_per_beat=480, notes=[], tokens=tokens(pitches), melody_tokens=[],
        tempo_map=[TempoChange(0, 500_000)], time_signatures=[TimeSignature(0, 4, 4)],
    )


def stream(pitches: list[int], positions: list[float] | None = None) -> PracticeStream:
    sequence = tokens(pitches, positions)
    return PracticeStream("stream", "session", sequence[0].position, sequence[-1].position, sequence)


def test_midi_import_selects_hands_and_retains_separate_melody(tmp_path: Path):
    path = tmp_path / "P042TEST.mid"
    write_midi(path)

    result = import_midi(path)

    assert result.page == 42
    assert result.title == "p042 Test  Title"
    assert result.tokens[0].pitches == (48, 60, 64)
    assert result.tokens[0].left_pitches == (48,)
    assert result.tokens[0].right_pitches == (60, 64)
    assert result.melody_tokens[0].pitches == (72,)
    assert 30 not in {note.pitch for note in result.notes}
    assert [change.beat for change in result.tempo_map] == [0, 2]
    assert result.time_signatures[0].numerator == 3
    assert [token.position for token in result.tokens] == [0, 2]


def test_directory_import_reports_bad_file_without_changing_good_file(tmp_path: Path):
    good = tmp_path / "P001GOOD.mid"
    bad = tmp_path / "P002BAD.mid"
    write_midi(good)
    bad.write_bytes(b"not midi")
    before = bad.read_bytes()

    works, report = import_reference_directory(tmp_path)

    assert len(works) == 1
    assert report["discovered"] == 2
    assert report["errors"][0]["file"] == bad.name
    assert bad.read_bytes() == before


def test_weighted_alignment_finds_partial_start_and_tolerates_octave_error():
    reference = work("target", [48, 50, 52, 53, 55, 57, 59, 60, 62, 64, 65, 67])
    practice = stream([53, 55, 69, 59, 60, 61, 62], [0, 0.8, 1.6, 2.4, 3.2, 3.3, 4.0])

    result = weighted_local_alignment(practice, reference)

    assert result is not None
    assert result.score_start_beat == 3
    assert result.score_end_beat >= 8
    assert result.evidence["octave_notes"] >= 1
    assert result.aligned_note_count > result.extra_note_count


def test_dtw_is_global_tempo_invariant_and_uses_score_subsequence():
    reference = work("target", [40, 42, 44, 45, 47, 49, 51, 52, 54, 56, 57, 59])
    practice = stream([45, 47, 49, 51, 52, 54], [0, 1.4, 2.8, 4.2, 5.6, 7.0])

    result = subsequence_dtw(practice, reference)

    assert result is not None
    assert result.score_start_beat == 3
    assert result.score_end_beat == 8
    assert result.aligned_note_count == 6
    assert result.estimated_tempo_ratio == 2.8


def test_landmarks_reject_transposed_sequence_and_find_absolute_pitch_seed():
    reference = work("target", [60, 62, 64, 65, 67, 69, 71, 72, 74])
    exact = landmark_seed_and_extend(stream([64, 65, 67, 69, 71], [0, 0.5, 1, 1.5, 2]), reference)
    transposed = landmark_seed_and_extend(stream([66, 67, 69, 71, 73], [0, 0.5, 1, 1.5, 2]), reference)

    assert exact is not None
    assert exact.score_start_beat == 2
    assert exact.evidence["landmark_votes"] >= 3
    assert transposed is None


def test_practice_loader_reads_notes_not_phrase_attempts_and_chunks_deterministically(tmp_path: Path):
    database = tmp_path / "practice.sqlite3"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE notes (id TEXT, session_id TEXT, note INTEGER, started_at REAL)")
        conn.executemany(
            "INSERT INTO notes VALUES (?, ?, ?, ?)",
            [(f"n{i}", "s1", 60 + i % 5, i * 0.5) for i in range(12)],
        )

    first = load_practice_streams(database, min_onsets=4, max_onsets=8, overlap=2)
    second = load_practice_streams(database, min_onsets=4, max_onsets=8, overlap=2)

    assert [item.id for item in first] == [item.id for item in second]
    assert [len(item.tokens) for item in first] == [8, 6]


def result(reference: ScoreWork, stream_id: str, start: float, end: float, confidence: float = 0.8) -> MatchResult:
    return MatchResult(
        stable_id(stream_id, start, end), "weighted-local", stream_id, reference.id, reference.title,
        start, end, 10, 20, confidence, 12, 1, 1, 0.5, {},
    )


def test_passage_proposals_require_repeated_attempts_and_keep_alternates():
    reference = work("target", list(range(40, 72)))
    matches = [result(reference, "a", 4.2, 11.8), result(reference, "b", 4.5, 12.2), result(reference, "one-off", 20, 25)]

    proposals = propose_passages(matches, [reference])

    assert len(proposals) == 1
    assert proposals[0].attempt_count == 2
    assert proposals[0].score_start_beat == 4
    assert proposals[0].score_end_beat == 12
    assert len(proposals[0].alternate_boundaries) == 2


def test_review_page_embeds_playback_and_label_export(tmp_path: Path):
    reference = work("target", [60, 62, 64, 65, 67, 69])
    practice = stream([60, 62, 64, 65, 67, 69])
    match = weighted_local_alignment(practice, reference)
    output = tmp_path / "review.html"

    write_review_page(output, [match], [practice], [reference])

    text = output.read_text()
    assert "Play captured" in text
    assert "Play reference" in text
    assert "Export review labels" in text
    assert "AudioContext" in text
    assert "SplendidGrandPiano" in text
    assert "smplr@1.0.0" in text
    assert "createOscillator" not in text
    assert json.dumps(match.id) in text
