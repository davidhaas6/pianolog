from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import replace
from statistics import median

from .models import MatchResult, OnsetToken, PracticeStream, ScoreWork, stable_id


def _note_overlap(left: tuple[int, ...], right: tuple[int, ...]) -> tuple[int, int, int]:
    remaining = list(right)
    exact = 0
    octave = 0
    for pitch in left:
        if pitch in remaining:
            remaining.remove(pitch)
            exact += 1
        elif pitch - 12 in remaining:
            remaining.remove(pitch - 12)
            octave += 1
        elif pitch + 12 in remaining:
            remaining.remove(pitch + 12)
            octave += 1
    unmatched = len(left) + len(right) - 2 * (exact + octave)
    return exact, octave, unmatched


def _token_score(performance: OnsetToken, score: OnsetToken) -> float:
    exact, octave, unmatched = _note_overlap(performance.pitches, score.pitches)
    value = 2.2 * exact + 0.55 * octave - 0.85 * unmatched
    if performance.bass == score.bass:
        value += 0.35
    if performance.top == score.top:
        value += 0.35
    return value if exact or octave else min(value, -1.5)


def _tempo_ratio(
    performance: list[OnsetToken], work: ScoreWork, pi: int, pj: int, si: int, sj: int
) -> float | None:
    if pj <= pi or sj <= si:
        return None
    score_beats = work.tokens[sj].position - work.tokens[si].position
    if score_beats <= 0:
        return None
    observed_seconds_per_beat = (performance[pj].position - performance[pi].position) / score_beats
    tempo = next(
        (change for change in reversed(work.tempo_map) if change.beat <= work.tokens[si].position),
        work.tempo_map[0],
    )
    reference_seconds_per_beat = tempo.microseconds_per_beat / 1_000_000
    return observed_seconds_per_beat / reference_seconds_per_beat


def _result(
    approach: str,
    stream: PracticeStream,
    work: ScoreWork,
    pi: int,
    pj: int,
    si: int,
    sj: int,
    confidence: float,
    aligned: int,
    missed: int,
    extra: int,
    evidence: dict,
) -> MatchResult:
    return MatchResult(
        id=stable_id("score-match", approach, stream.id, work.id, pi, pj, si, sj),
        approach=approach,
        stream_id=stream.id,
        work_id=work.id,
        title=work.title,
        score_start_beat=work.tokens[si].position,
        score_end_beat=work.tokens[sj].position,
        captured_start_time=stream.tokens[pi].position,
        captured_end_time=stream.tokens[pj].position,
        confidence=max(0.0, min(1.0, confidence)),
        aligned_note_count=aligned,
        missed_note_count=missed,
        extra_note_count=extra,
        estimated_tempo_ratio=_tempo_ratio(stream.tokens, work, pi, pj, si, sj),
        evidence=evidence,
    )


def weighted_local_alignment(stream: PracticeStream, work: ScoreWork) -> MatchResult | None:
    performance, score = stream.tokens, work.tokens
    if not performance or not score:
        return None
    rows, columns = len(performance) + 1, len(score) + 1
    values = [[0.0] * columns for _ in range(rows)]
    moves = [[0] * columns for _ in range(rows)]
    best = (0.0, 0, 0)
    gap = -1.35
    for i in range(1, rows):
        for j in range(1, columns):
            choices = (0.0, values[i - 1][j - 1] + _token_score(performance[i - 1], score[j - 1]), values[i - 1][j] + gap, values[i][j - 1] + gap)
            move = max(range(4), key=choices.__getitem__)
            values[i][j] = choices[move]
            moves[i][j] = move
            if choices[move] > best[0]:
                best = (choices[move], i, j)
    raw_score, i, j = best
    if raw_score <= 0:
        return None
    end_i, end_j = i - 1, j - 1
    aligned = missed = extra = exact = octave = 0
    while i > 0 and j > 0 and values[i][j] > 0:
        move = moves[i][j]
        if move == 1:
            matched, octaves, unmatched = _note_overlap(performance[i - 1].pitches, score[j - 1].pitches)
            exact += matched
            octave += octaves
            aligned += matched + octaves
            extra += max(0, unmatched - max(0, len(score[j - 1].pitches) - len(performance[i - 1].pitches)))
            missed += max(0, len(score[j - 1].pitches) - matched - octaves)
            i -= 1
            j -= 1
        elif move == 2:
            extra += len(performance[i - 1].pitches)
            i -= 1
        elif move == 3:
            missed += len(score[j - 1].pitches)
            j -= 1
        else:
            break
    start_i, start_j = i, j
    total = aligned + missed + extra
    coverage = (end_i - start_i + 1) / max(1, len(performance))
    confidence = (aligned / max(1, total)) * min(1.0, aligned / 10) * (0.55 + 0.45 * coverage)
    return _result(
        "weighted-local", stream, work, start_i, end_i, start_j, end_j, confidence,
        aligned, missed, extra,
        {"alignment_score": round(raw_score, 4), "exact_notes": exact, "octave_notes": octave,
         "coverage": round(coverage, 4), "explanation": "local pitch/chord alignment with reduced octave penalties"},
    )


def subsequence_dtw(stream: PracticeStream, work: ScoreWork) -> MatchResult | None:
    """Align the full performance chunk to any score subsequence with rhythm-aware gaps."""
    perf, score = stream.tokens, work.tokens
    if len(perf) < 2 or len(score) < 2:
        return None
    perf_gaps = [perf[i].position - perf[i - 1].position for i in range(1, len(perf))]
    pulse = median(g for g in perf_gaps if g > 0) if any(g > 0 for g in perf_gaps) else 1.0
    n, m = len(perf), len(score)
    inf = float("inf")
    costs = [[inf] * (m + 1) for _ in range(n + 1)]
    moves = [[0] * (m + 1) for _ in range(n + 1)]
    for j in range(m + 1):
        costs[0][j] = 0.0
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            exact, octave, unmatched = _note_overlap(perf[i - 1].pitches, score[j - 1].pitches)
            pitch_cost = 0.75 * unmatched + 0.35 * octave
            if exact + octave == 0:
                pitch_cost += 2.0
            rhythm_cost = 0.0
            if i > 1 and j > 1:
                observed = max(1e-4, (perf[i - 1].position - perf[i - 2].position) / pulse)
                expected_gap = score[j - 1].position - score[j - 2].position
                local_score_pulse = max(0.125, expected_gap)
                rhythm_cost = min(2.0, abs(math.log(max(1e-4, observed / local_score_pulse)))) * 0.45
            choices = (costs[i - 1][j - 1] + pitch_cost + rhythm_cost, costs[i - 1][j] + 1.6, costs[i][j - 1] + 1.25)
            move = min(range(3), key=choices.__getitem__)
            costs[i][j] = choices[move]
            moves[i][j] = move + 1
    end_j = min(range(1, m + 1), key=lambda j: costs[n][j])
    total_cost = costs[n][end_j]
    i, j = n, end_j
    aligned = missed = extra = octave = 0
    while i > 0 and j > 0:
        move = moves[i][j]
        if move == 1:
            exact, octaves, _ = _note_overlap(perf[i - 1].pitches, score[j - 1].pitches)
            aligned += exact + octaves
            octave += octaves
            missed += max(0, len(score[j - 1].pitches) - exact - octaves)
            extra += max(0, len(perf[i - 1].pitches) - exact - octaves)
            i -= 1
            j -= 1
        elif move == 2:
            extra += len(perf[i - 1].pitches)
            i -= 1
        else:
            missed += len(score[j - 1].pitches)
            j -= 1
    start_j = j
    total = aligned + missed + extra
    confidence = aligned / max(1, total) * math.exp(-total_cost / max(1, n * 3.0)) * min(1.0, aligned / 10)
    return _result(
        "subsequence-dtw", stream, work, 0, n - 1, start_j, end_j - 1, confidence,
        aligned, missed, extra,
        {"dtw_cost": round(total_cost, 4), "octave_notes": octave, "normalized_cost": round(total_cost / n, 4),
         "explanation": "subsequence DTW combining absolute pitch and locally normalized onset gaps"},
    )


def _landmarks(tokens: list[OnsetToken]) -> list[tuple[tuple, int, float]]:
    landmarks = []
    for i in range(len(tokens) - 2):
        first, middle, last = tokens[i : i + 3]
        whole = last.position - first.position
        if whole <= 0:
            continue
        ratio = round((middle.position - first.position) / whole * 8) / 8
        key = (first.top, middle.top, last.top, ratio)
        landmarks.append((key, i, whole))
    return landmarks


def landmark_seed_and_extend(stream: PracticeStream, work: ScoreWork) -> MatchResult | None:
    perf_landmarks = _landmarks(stream.tokens)
    score_by_key: dict[tuple, list[tuple[int, float]]] = defaultdict(list)
    for key, index, duration in _landmarks(work.tokens):
        score_by_key[key].append((index, duration))
    votes: Counter[tuple[int, int]] = Counter()
    scales: dict[tuple[int, int], list[float]] = defaultdict(list)
    for key, pi, perf_duration in perf_landmarks:
        for si, score_duration in score_by_key.get(key, []):
            offset = si - pi
            scale = perf_duration / max(score_duration, 1e-6)
            bucket = round(scale * 4)
            votes[(offset, bucket)] += 1
            scales[(offset, bucket)].append(scale)
    if not votes:
        return None
    seed, vote_count = votes.most_common(1)[0]
    # One coincidental three-note shape is too weak to identify a work.
    if vote_count < 2:
        return None
    offset, _ = seed
    score_start = max(0, offset - 8)
    score_end = min(len(work.tokens), offset + len(stream.tokens) + 8)
    sliced = replace(work, tokens=work.tokens[score_start:score_end])
    extended = weighted_local_alignment(stream, sliced)
    if extended is None:
        return None
    local_start = next(i for i, token in enumerate(work.tokens) if token.position == extended.score_start_beat)
    local_end = next(i for i, token in enumerate(work.tokens) if token.position == extended.score_end_beat)
    perf_start = next(i for i, token in enumerate(stream.tokens) if token.position == extended.captured_start_time)
    perf_end = max(i for i, token in enumerate(stream.tokens) if token.position == extended.captured_end_time)
    confidence = extended.confidence * min(1.0, vote_count / 4) * 0.9 + min(0.1, vote_count / 100)
    return _result(
        "landmark-seed-extend", stream, work, perf_start,
        perf_end, local_start, local_end, confidence,
        extended.aligned_note_count, extended.missed_note_count, extended.extra_note_count,
        {"landmark_votes": vote_count, "vote_offset": offset, "seed_tempo_scale": round(median(scales[seed]), 4),
         "extension_score": extended.evidence["alignment_score"],
         "explanation": "tempo-ratio landmark votes followed by error-tolerant local extension"},
    )


MATCHERS = {
    "weighted-local": weighted_local_alignment,
    "subsequence-dtw": subsequence_dtw,
    "landmark-seed-extend": landmark_seed_and_extend,
}


def _candidate_works(stream: PracticeStream, works: list[ScoreWork], limit: int) -> list[ScoreWork]:
    """Consider every work with a cheap absolute-pitch retrieval score before DP."""
    perf_hist = Counter(p for token in stream.tokens for p in token.pitches)
    perf_pairs = Counter((stream.tokens[i].top, stream.tokens[i + 1].top) for i in range(len(stream.tokens) - 1))
    ranked = []
    for work in works:
        score_hist = Counter(p for token in work.tokens for p in token.pitches)
        score_pairs = Counter((work.tokens[i].top, work.tokens[i + 1].top) for i in range(len(work.tokens) - 1))
        pitch_overlap = sum((perf_hist & score_hist).values()) / max(1, sum(perf_hist.values()))
        pair_overlap = sum((perf_pairs & score_pairs).values()) / max(1, sum(perf_pairs.values()))
        ranked.append((0.45 * pitch_overlap + 0.55 * pair_overlap, work.source_file, work))
    return [item[2] for item in sorted(ranked, key=lambda item: (-item[0], item[1]))[:limit]]


def match_corpus(
    streams: list[PracticeStream], works: list[ScoreWork], *, candidate_limit: int = 8,
    approaches: tuple[str, ...] = tuple(MATCHERS), min_confidence: float = 0.15,
) -> list[MatchResult]:
    results = []
    for stream in streams:
        candidates = _candidate_works(stream, works, min(candidate_limit, len(works)))
        for approach in approaches:
            matcher = MATCHERS[approach]
            ranked = sorted(
                (result for work in candidates if (result := matcher(stream, work)) is not None),
                key=lambda result: (-result.confidence, result.work_id),
            )
            if not ranked:
                continue
            best = ranked[0]
            runner_up = ranked[1].confidence if len(ranked) > 1 else 0.0
            margin = max(0.0, best.confidence - runner_up)
            best.confidence = min(1.0, best.confidence * 0.85 + margin * 0.3)
            best.evidence.update({"candidate_count": len(candidates), "runner_up_confidence": round(runner_up, 4), "confidence_margin": round(margin, 4)})
            if best.confidence >= min_confidence:
                results.append(best)
    return results
