"""The four baselines from paper Section VI-B.

All methods use only each rater's latest rating per subject, so repeated
ratings (spam) are not counted. Every method returns a score in [0, 1] and
0.5 when it has no evidence.
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Dict, Iterable

from .model import DAY, DEFAULT_PARAMS, Key, Rating, RaterProfile, latest_ratings


def _group(ratings, now):
    latest, _ = latest_ratings(ratings, now)
    by = defaultdict(list)
    for r in latest.values():
        by[(r.subject, r.context)].append(r)
    return by


def _wavg(pairs):
    tw = sum(w for w, _ in pairs)
    return sum(w * x for w, x in pairs) / tw if tw > 0 else 0.5


def simple_average(ratings: Iterable[Rating], profiles: Dict[str, RaterProfile], now: float) -> Dict[Key, float]:
    return {k: _wavg([(1.0, r.normalized) for r in rs]) for k, rs in _group(ratings, now).items()}


def weighted_average(ratings, profiles, now) -> Dict[Key, float]:
    """1.0 for verified ratings, 0.5 for the rest."""
    return {k: _wavg([(1.0 if r.verified else 0.5, r.normalized) for r in rs]) for k, rs in _group(ratings, now).items()}


def time_decay_average(ratings, profiles, now, half_life_days: float = DEFAULT_PARAMS.half_life_days) -> Dict[Key, float]:
    lam = math.log(2.0) / half_life_days
    return {
        k: _wavg([(math.exp(-lam * max(0.0, now - r.timestamp) / DAY), r.normalized) for r in rs])
        for k, rs in _group(ratings, now).items()
    }


def stake_weighted_average(ratings, profiles, now) -> Dict[Key, float]:
    """Weights each rating by the rater's stake alone."""
    out = {}
    for k, rs in _group(ratings, now).items():
        pairs = [((profiles.get(r.rater).stake if profiles.get(r.rater) else 0.0), r.normalized) for r in rs]
        out[k] = _wavg(pairs)
    return out


BASELINES = {
    "simple": simple_average,
    "weighted": weighted_average,
    "time_decay": time_decay_average,
    "stake_weighted": stake_weighted_average,
}
