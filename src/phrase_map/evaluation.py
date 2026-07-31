from __future__ import annotations

import random
import time
from collections import defaultdict

from .matching import MATCHERS
from .models import OnsetToken, PracticeStream, ScoreWork, stable_id


CORRUPTION_LEVELS = {
    "clean": {},
    "tempo": {"tempo_scale": 1.6},
    "drift-jitter": {"tempo_scale": 0.75, "drift": 0.012, "jitter": 0.035},
    "missing-added": {"missing_rate": 0.18, "added_rate": 0.12},
    "octave-partial": {"octave_rate": 0.18, "partial": 3},
    "restart-heavy": {"missing_rate": 0.1, "added_rate": 0.08, "restart": 4, "drift": 0.008},
}


def corrupt_excerpt(
    work: ScoreWork, start: int, length: int, *, seed: int, tempo_scale: float = 1.0,
    drift: float = 0.0, jitter: float = 0.0, missing_rate: float = 0.0,
    added_rate: float = 0.0, octave_rate: float = 0.0, partial: int = 0,
    restart: int = 0,
) -> tuple[PracticeStream, tuple[float, float]]:
    rng = random.Random(seed)
    source = work.tokens[start : start + length]
    ground_truth = (source[min(partial, len(source) - 1)].position, source[-1].position)
    source = source[partial:]
    generated: list[OnsetToken] = []
    origin = source[0].position
    for index, token in enumerate(source):
        if rng.random() < missing_rate:
            continue
        pitches = tuple(p + (12 if rng.random() < octave_rate else 0) for p in token.pitches)
        elapsed = token.position - origin
        time = elapsed * tempo_scale * (1 + drift * index) + rng.uniform(-jitter, jitter)
        generated.append(OnsetToken(max(0.0, time), pitches))
        if rng.random() < added_rate:
            generated.append(OnsetToken(max(0.0, time + 0.03), (rng.randint(36, 84),)))
    if restart and len(generated) > restart:
        prefix = generated[:restart]
        shift = prefix[-1].position + 0.3
        generated = prefix + [OnsetToken(token.position + shift, token.pitches) for token in generated]
    generated.sort(key=lambda token: token.position)
    stream_id = stable_id("synthetic", work.id, start, length, seed, tempo_scale, drift, missing_rate)
    stream = PracticeStream(stream_id, "synthetic", generated[0].position, generated[-1].position, generated)
    return stream, ground_truth


def run_synthetic_benchmark(
    works: list[ScoreWork], *, examples_per_level: int = 8, seed: int = 20260712,
) -> dict:
    eligible = [work for work in works if len(work.tokens) >= 32]
    rng = random.Random(seed)
    cases = []
    for level, parameters in CORRUPTION_LEVELS.items():
        for case_index in range(examples_per_level):
            work = eligible[(case_index + rng.randrange(len(eligible))) % len(eligible)]
            length = min(40, len(work.tokens) - 2)
            start = rng.randrange(0, len(work.tokens) - length + 1)
            stream, truth = corrupt_excerpt(work, start, length, seed=rng.randrange(2**31), **parameters)
            cases.append((level, work, stream, truth))
    rows = []
    aggregates: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for level, true_work, stream, truth in cases:
        for approach, matcher in MATCHERS.items():
            started = time.perf_counter()
            candidates = []
            for work in works:
                result = matcher(stream, work)
                if result is not None:
                    candidates.append(result)
            result = max(candidates, key=lambda item: (item.confidence, item.work_id)) if candidates else None
            runtime_sec = time.perf_counter() - started
            correct_song = result is not None and result.work_id == true_work.id
            location_error = None
            correct_location = False
            if correct_song:
                location_error = abs(result.score_start_beat - truth[0]) + abs(result.score_end_beat - truth[1])
                correct_location = location_error <= 4.0
            row = {
                "level": level, "approach": approach, "stream_id": stream.id,
                "true_work_id": true_work.id, "predicted_work_id": result.work_id if result else None,
                "correct_song": correct_song, "correct_location": correct_location,
                "location_error_beats": location_error, "confidence": result.confidence if result else 0.0,
                "runtime_sec": runtime_sec,
            }
            rows.append(row)
            aggregates[(approach, level)].append(row)
    summary = []
    for (approach, level), group in sorted(aggregates.items()):
        summary.append({
            "approach": approach, "level": level, "case_count": len(group),
            "song_accuracy": sum(row["correct_song"] for row in group) / len(group),
            "location_accuracy": sum(row["correct_location"] for row in group) / len(group),
            "confident_coverage": sum(row["confidence"] >= 0.35 for row in group) / len(group),
            "mean_runtime_sec": sum(row["runtime_sec"] for row in group) / len(group),
        })
    return {"seed": seed, "examples_per_level": examples_per_level, "summary": summary, "cases": rows}


def balanced_gate_scores(benchmark: dict, review_labels: list[dict]) -> list[dict]:
    """Compute the documented equal accuracy/coverage gate after human labels exist."""
    synthetic: dict[str, list[dict]] = defaultdict(list)
    for row in benchmark.get("cases", []):
        synthetic[row["approach"]].append(row)
    human: dict[str, list[dict]] = defaultdict(list)
    for row in review_labels:
        if row.get("approach"):
            human[row["approach"]].append(row)
    scores = []
    for approach in MATCHERS:
        synthetic_rows = synthetic.get(approach, [])
        human_rows = human.get(approach, [])
        identification = sum(row.get("correct_song") and row.get("correct_location") for row in synthetic_rows) / max(1, len(synthetic_rows))
        if human_rows:
            identification = (
                identification
                + sum(row.get("song") == "correct" and row.get("span") == "useful" for row in human_rows)
                / len(human_rows)
            ) / 2
        coverage = sum(row.get("confidence", 0) >= 0.35 for row in synthetic_rows) / max(1, len(synthetic_rows))
        boundary = sum(row.get("boundary") in {"good", "useful"} for row in human_rows) / max(1, len(human_rows))
        useful_coverage = (coverage + boundary) / 2 if human_rows else coverage
        runtime = sum(row.get("runtime_sec", 0.0) for row in synthetic_rows) / max(1, len(synthetic_rows))
        scores.append({
            "approach": approach, "identification_accuracy": identification,
            "useful_coverage": useful_coverage,
            "balanced_score": (identification + useful_coverage) / 2,
            "mean_runtime_sec": runtime,
            "inspectability": "explicit alignment counts and evidence",
        })
    return sorted(scores, key=lambda row: (-row["balanced_score"], row["mean_runtime_sec"], row["approach"]))
