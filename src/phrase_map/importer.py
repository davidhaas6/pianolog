from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

import mido

from .models import OnsetToken, ScoreNote, ScoreWork, TempoChange, TimeSignature, stable_id

# MIDI channels are zero-indexed in mido. The source collection documents them
# as one-indexed channels 3 (left), 4 (right), and 5 (melody evidence).
HAND_CHANNELS = {2: "left", 3: "right"}
MELODY_CHANNEL = 4


def _clean_text(value: str) -> str:
    return "".join(
        character if unicodedata.category(character) != "Cc" else " "
        for character in value
    ).strip()


def _page_from_name(path: Path) -> int | None:
    match = re.match(r"P(\d{3})", path.stem, re.IGNORECASE)
    return int(match.group(1)) if match else None


def _make_tokens(notes: list[ScoreNote], include_melody: bool = False) -> list[OnsetToken]:
    grouped: dict[float, list[ScoreNote]] = defaultdict(list)
    for note in notes:
        if include_melody == (note.hand == "melody"):
            grouped[note.onset_beat].append(note)
    tokens = []
    for beat, group in sorted(grouped.items()):
        pitches = tuple(sorted({note.pitch for note in group}))
        tokens.append(
            OnsetToken(
                position=beat,
                pitches=pitches,
                left_pitches=tuple(sorted({n.pitch for n in group if n.hand == "left"})),
                right_pitches=tuple(sorted({n.pitch for n in group if n.hand == "right"})),
                melody_pitches=tuple(sorted({n.pitch for n in group if n.hand == "melody"})),
            )
        )
    return tokens


def import_midi(path: Path) -> ScoreWork:
    midi = mido.MidiFile(path)
    if midi.type != 0:
        raise ValueError(f"expected format-0 MIDI, found format {midi.type}")
    tick = 0
    title = path.stem
    active: dict[tuple[int, int], list[int]] = defaultdict(list)
    notes: list[ScoreNote] = []
    tempos: list[TempoChange] = []
    signatures: list[TimeSignature] = []
    for message in midi.tracks[0]:
        tick += message.time
        beat = tick / midi.ticks_per_beat
        if message.type == "track_name":
            title = _clean_text(message.name) or title
        elif message.type == "set_tempo":
            tempos.append(TempoChange(beat, message.tempo))
        elif message.type == "time_signature":
            signatures.append(TimeSignature(beat, message.numerator, message.denominator))
        if not hasattr(message, "channel"):
            continue
        hand = HAND_CHANNELS.get(message.channel)
        if message.channel == MELODY_CHANNEL:
            hand = "melody"
        if hand is None:
            continue
        key = (message.channel, message.note) if hasattr(message, "note") else None
        if message.type == "note_on" and message.velocity > 0:
            active[key].append(tick)
        elif key is not None and (
            message.type == "note_off" or (message.type == "note_on" and message.velocity == 0)
        ):
            starts = active.get(key)
            if starts:
                start = starts.pop(0)
                notes.append(
                    ScoreNote(
                        pitch=message.note,
                        onset_beat=start / midi.ticks_per_beat,
                        duration_beats=max(0.0, (tick - start) / midi.ticks_per_beat),
                        hand=hand,
                        channel=message.channel + 1,
                    )
                )
    canonical = [note for note in notes if note.hand in {"left", "right"}]
    if not canonical:
        raise ValueError("no notes found on canonical channels 3 and 4")
    source_key = path.name.lower()
    return ScoreWork(
        id=stable_id("score-work", source_key),
        source_file=path.name,
        title=title,
        page=_page_from_name(path),
        ticks_per_beat=midi.ticks_per_beat,
        notes=notes,
        tokens=_make_tokens(canonical),
        melody_tokens=_make_tokens([n for n in notes if n.hand == "melody"], include_melody=True),
        tempo_map=tempos or [TempoChange(0.0, 500_000)],
        time_signatures=signatures or [TimeSignature(0.0, 4, 4)],
    )


def import_reference_directory(reference_dir: Path) -> tuple[list[ScoreWork], dict]:
    works: list[ScoreWork] = []
    files = sorted([*reference_dir.glob("*.mid"), *reference_dir.glob("*.midi")])
    report = {"reference_directory": str(reference_dir), "discovered": len(files), "imported": [], "errors": []}
    for path in files:
        try:
            work = import_midi(path)
        except Exception as error:  # A corrupt file must not abort the corpus import.
            report["errors"].append({"file": path.name, "error": f"{type(error).__name__}: {error}"})
            continue
        works.append(work)
        report["imported"].append(
            {"file": path.name, "work_id": work.id, "title": work.title, "token_count": len(work.tokens)}
        )
    return works, report


def write_reference_artifacts(works: list[ScoreWork], report: dict, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "references.json").write_text(
        json.dumps([work.as_dict() for work in works], indent=2, ensure_ascii=False)
    )
    (output_dir / "import-report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
