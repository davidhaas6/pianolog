from __future__ import annotations

from collections import defaultdict
from statistics import mean

from .models import MatchResult, PassageProposal, ScoreWork, stable_id


def _measure_length(work: ScoreWork, beat: float) -> float | None:
    signatures = [signature for signature in work.time_signatures if signature.beat <= beat]
    if not signatures:
        return None
    signature = signatures[-1]
    return signature.numerator * 4 / signature.denominator


def _snap(work: ScoreWork, beat: float) -> float:
    measure = _measure_length(work, beat)
    if measure:
        measure_boundary = round(beat / measure) * measure
        if abs(measure_boundary - beat) <= 0.75:
            return measure_boundary
    return round(beat * 2) / 2


def propose_passages(
    matches: list[MatchResult], works: list[ScoreWork], *, min_attempts: int = 2,
    boundary_tolerance_beats: float = 2.0, min_confidence: float = 0.35,
) -> list[PassageProposal]:
    """Cluster repeated score-coordinate ranges; one-offs remain ordinary matches."""
    work_by_id = {work.id: work for work in works}
    grouped: dict[str, list[MatchResult]] = defaultdict(list)
    for match in matches:
        if match.confidence >= min_confidence and match.work_id in work_by_id:
            grouped[match.work_id].append(match)
    proposals = []
    for work_id, work_matches in sorted(grouped.items()):
        clusters: list[list[MatchResult]] = []
        for match in sorted(work_matches, key=lambda item: (item.score_start_beat, item.score_end_beat, item.id)):
            target = next(
                (cluster for cluster in clusters
                 if abs(mean(m.score_start_beat for m in cluster) - match.score_start_beat) <= boundary_tolerance_beats
                 and abs(mean(m.score_end_beat for m in cluster) - match.score_end_beat) <= boundary_tolerance_beats),
                None,
            )
            if target is None:
                clusters.append([match])
            else:
                target.append(match)
        for cluster in clusters:
            # Count distinct captured streams, not three approaches voting on one attempt.
            by_stream: dict[str, MatchResult] = {}
            for match in sorted(cluster, key=lambda item: (-item.confidence, item.approach)):
                by_stream.setdefault(match.stream_id, match)
            attempts = list(by_stream.values())
            if len(attempts) < min_attempts:
                continue
            work = work_by_id[work_id]
            start = _snap(work, mean(match.score_start_beat for match in attempts))
            end = _snap(work, mean(match.score_end_beat for match in attempts))
            alternatives = sorted(
                ({"start_beat": match.score_start_beat, "end_beat": match.score_end_beat} for match in attempts),
                key=lambda item: (item["start_beat"], item["end_beat"]),
            )
            proposals.append(
                PassageProposal(
                    id=stable_id("practice-passage", work_id, start, end), work_id=work_id,
                    title=work.title, score_start_beat=start, score_end_beat=end,
                    attempt_count=len(attempts), confidence=mean(match.confidence for match in attempts),
                    alternate_boundaries=alternatives,
                )
            )
    return proposals
