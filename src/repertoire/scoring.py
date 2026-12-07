from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from math import isfinite
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class Settings:
    min_method_score: float = .5
    min_agreeing_methods: int = 2
    strict_agreeing_methods: int = 3
    exclude_onset_gaps_longer_than_seconds: float = 5
    rank_by: str = "recognized_seconds"

    def __post_init__(self):
        if not 0 <= self.min_method_score <= 1:
            raise ValueError("invalid confidence threshold")
        if not 1 <= self.min_agreeing_methods <= self.strict_agreeing_methods <= 3:
            raise ValueError("invalid agreement thresholds")
        gap = self.exclude_onset_gaps_longer_than_seconds
        if not isfinite(gap) or gap < 0 or self.rank_by not in {"recognized_seconds", "days_heard"}:
            raise ValueError("invalid gap or ranking")


def spans(excerpts, rules):
    """Sweep clipped half-open candidate intervals. Each excerpt votes independently."""
    events = defaultdict(list)
    for stream, onsets, candidates in excerpts:
        for cid, method, work, start, end, score in candidates:
            if score < rules.min_method_score:
                continue
            key = (stream, work, method, cid)
            for a, b in zip(onsets, onsets[1:]):
                if b-a > rules.exclude_onset_gaps_longer_than_seconds:
                    continue
                lo, hi = max(start, a), min(end, b)
                if lo < hi:
                    events[lo].append((True, key))
                    events[hi].append((False, key))

    active = set()
    previous = None
    for t in sorted(events):
        groups = defaultdict(dict)
        for stream, work, method, cid in active:
            groups[stream, work][method] = cid
        support = defaultdict(list)
        for (_, work), votes in groups.items():
            if len(votes) >= rules.min_agreeing_methods:
                support[work].append(votes)
        if len(support) == 1:
            work, votes = next(iter(support.items()))
            count = max(map(len, votes))
            ids = tuple(sorted(cid for group in votes for cid in group.values()))
            start = previous
            while start < t:
                day = datetime.fromtimestamp(start, NY).date()
                midnight = datetime.combine(day + timedelta(days=1), time.min, NY).timestamp()
                end = min(t, midnight)
                yield work, start, end, day.isoformat(), count, ids
                start = end
        for add, key in sorted(events[t]):
            if add:
                active.add(key)
            else:
                active.remove(key)
        previous = t
