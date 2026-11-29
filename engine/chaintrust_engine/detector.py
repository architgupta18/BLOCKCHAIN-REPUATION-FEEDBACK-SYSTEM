"""Heuristic graph-based anomaly detector (first version).

The paper (Section IV-D) designs a detector that moves accounts through risk
states A (normal) -> B (watch) -> C (flagged) -> D (confirmed) using graph
features. This module is a simple, transparent first implementation of
those features. It is NOT evaluated (no precision/recall yet) and only
produces the anomaly input A_j for the scoring engine. It never confirms
an account on its own: state D requires a human/governance decision, and
only state D may lead to slashing.

Features per rater (each in [0, 1]):
  reciprocal   share of the rater's subjects who also rated the rater back
  cohort       share of co-raters on the same subjects whose first activity
               falls within `cohort_window` of this rater's first activity
  burst        share of the rater's ratings that landed in a burst (a
               subject receiving >= burst_min ratings within burst_window)
  overlap      mean Jaccard overlap between the rater's subject set and that
               of each co-rater (rings rate the same targets)
  unverified   share of the rater's ratings without an interaction token

cohort, burst and overlap are scaled by `unverified`: those patterns only
raise risk when they are not backed by confirmed orders.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, asdict
from typing import Dict, Iterable, Optional, Set

from .model import DAY, Rating, latest_ratings

STATES = ["A", "B", "C", "D"]


@dataclass
class RiskReport:
    rater: str
    risk: float
    state: str
    reciprocal: float
    cohort: float
    burst: float
    overlap: float
    unverified: float

    def to_dict(self):
        return asdict(self)


@dataclass(frozen=True)
class DetectorParams:
    cohort_window_days: float = 3.0
    burst_window_days: float = 2.0
    burst_min: int = 5
    w_reciprocal: float = 0.30
    w_cohort: float = 0.20
    w_burst: float = 0.20
    w_overlap: float = 0.15
    w_unverified: float = 0.15
    risk_cap: float = 0.8
    watch_threshold: float = 0.25
    flag_threshold: float = 0.45


def analyze(ratings: Iterable[Rating], now: float, params: DetectorParams = DetectorParams(),
            confirmed: Optional[Set[str]] = None) -> Dict[str, RiskReport]:
    p = params
    confirmed = confirmed or set()
    ratings = [r for r in ratings if r.timestamp <= now]
    latest, _ = latest_ratings(ratings, now)
    rs = list(latest.values())

    first_seen: Dict[str, float] = {}
    for r in ratings:
        first_seen[r.rater] = min(first_seen.get(r.rater, r.timestamp), r.timestamp)

    rated_by_rater: Dict[str, Set[str]] = defaultdict(set)
    raters_of: Dict[str, Set[str]] = defaultdict(set)
    times_of: Dict[str, list] = defaultdict(list)
    for r in rs:
        rated_by_rater[r.rater].add(r.subject)
        raters_of[r.subject].add(r.rater)
        times_of[r.subject].append(r.timestamp)
    for t in times_of.values():
        t.sort()

    def in_burst(subject: str, ts: float) -> bool:
        lo, hi = ts - p.burst_window_days * DAY / 2, ts + p.burst_window_days * DAY / 2
        return sum(1 for t in times_of[subject] if lo <= t <= hi) >= p.burst_min

    reports = {}
    for j, subjects in rated_by_rater.items():
        mine = [r for r in rs if r.rater == j]
        n = len(mine)
        reciprocal = sum(1 for s in subjects if j in rated_by_rater.get(s, set())) / len(subjects)
        co = set().union(*(raters_of[s] for s in subjects)) - {j}
        if co:
            close = sum(1 for c in co if abs(first_seen[c] - first_seen[j]) <= p.cohort_window_days * DAY)
            cohort = close / len(co)
            overlap = sum(
                len(subjects & rated_by_rater[c]) / len(subjects | rated_by_rater[c]) for c in co
            ) / len(co)
        else:
            cohort = overlap = 0.0
        burst = sum(1 for r in mine if in_burst(r.subject, r.timestamp)) / n
        unverified = sum(1 for r in mine if not r.verified) / n
        # Timing and overlap patterns are common among honest buyers too (a
        # popular stall gets bursts from the same crowd), so they only count
        # to the extent the account's ratings lack confirmed orders.
        raw = (p.w_reciprocal * reciprocal + p.w_unverified * unverified
               + unverified * (p.w_cohort * cohort + p.w_burst * burst + p.w_overlap * overlap))
        risk = min(p.risk_cap, raw)
        if j in confirmed:
            state = "D"
        elif risk >= p.flag_threshold:
            state = "C"
        elif risk >= p.watch_threshold:
            state = "B"
        else:
            state = "A"
        reports[j] = RiskReport(j, risk, state, reciprocal, cohort, burst, overlap, unverified)
    return reports
