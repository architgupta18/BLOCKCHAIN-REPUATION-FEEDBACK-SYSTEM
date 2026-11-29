"""Evidence-weighted Beta reputation model (paper Section V).

For a subject u in context c, every rating i from rater j is normalized to
r~_i = (stars - 1) / 4 and weighted by

    w_i = V_i * T_i * C_j * S_j * (1 - A_j) * k^(-1/2)                  (1)

  V_i  1.0 if the rating carries a valid interaction token, else 0.2; the
       total unverified weight per subject is capped relative to the
       verified weight.
  T_i  exp(-lambda * dt): half-life 90 days for positive evidence and three
       times longer for negative evidence (r~ < 0.5), so bad news lasts.
  C_j  rater credibility in [0.1, 1], starting at 0.3: posterior mean of
       agreement with the leave-one-out weighted consensus of other raters
       on the same subjects, lagged over three iterations.
  S_j  assurance: min(1, ln(1 + s/s0) / ln(1 + K)) for stake s, 0.7 for a
       credential-only identity, 0.05 for a bare wallet.
  A_j  anomaly risk in [0, 0.8] supplied by the graph detector.
  k    how many ratings this rater has made on this subject (wash trading).

Only each rater's latest rating per (subject, context) counts. The score is
a Beta posterior with prior alpha0 = beta0 = 1:

    alpha = alpha0 + sum w r~,   beta = beta0 + sum w (1 - r~)           (2)
    R = alpha / (alpha + beta),  kappa = W / (W + alpha0 + beta0)        (3)

and the engine also reports the lower credible bound (10th percentile).
Decay acts on evidence weight, so an idle subject drifts toward the prior
0.5, never toward zero.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field, asdict
from typing import Dict, Iterable, List, Optional, Tuple

from .betadist import beta_ppf

DAY = 86400.0
Key = Tuple[str, str]  # (subject, context)


@dataclass(frozen=True)
class Params:
    alpha0: float = 1.0
    beta0: float = 1.0
    verified_factor: float = 1.0
    unverified_factor: float = 0.2
    unverified_cap_ratio: float = 0.5  # max unverified weight = ratio * verified weight ...
    unverified_cap_floor: float = 0.5  # ... but never below this floor
    half_life_days: float = 90.0
    negative_half_life_multiplier: float = 3.0
    credibility_initial: float = 0.3
    credibility_min: float = 0.1
    credibility_max: float = 1.0
    credibility_prior_strength: float = 2.0
    credibility_iterations: int = 3
    stake_s0: float = 0.01
    stake_k: float = 10.0
    credential_assurance: float = 0.7
    bare_wallet_assurance: float = 0.05
    anomaly_cap: float = 0.8
    lower_bound_quantile: float = 0.10


DEFAULT_PARAMS = Params()


@dataclass
class Rating:
    rater: str
    subject: str
    stars: int
    timestamp: float  # unix seconds
    verified: bool = False
    context: str = "default"

    @property
    def normalized(self) -> float:
        return (self.stars - 1) / 4.0


@dataclass
class RaterProfile:
    stake: float = 0.0  # ETH
    credential: bool = False
    anomaly: float = 0.0  # A_j from the detector


@dataclass
class Score:
    subject: str
    context: str
    mean: float
    lower: float
    confidence: float
    alpha: float
    beta: float
    weight: float
    ratings: int
    verified_ratings: int

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class WeightedRating:
    rating: Rating
    weight: float
    factors: Dict[str, float] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Factor functions
# ---------------------------------------------------------------------------


def assurance(profile: Optional[RaterProfile], p: Params = DEFAULT_PARAMS) -> float:
    """S_j. A stake-backed identity counts concavely with a hard cap of 1."""
    if profile is None:
        return p.bare_wallet_assurance
    s_stake = 0.0
    if profile.stake > 0:
        s_stake = min(1.0, math.log(1.0 + profile.stake / p.stake_s0) / math.log(1.0 + p.stake_k))
    s_cred = p.credential_assurance if profile.credential else 0.0
    best = max(s_stake, s_cred)
    return best if best > 0 else p.bare_wallet_assurance


def time_factor(r: Rating, now: float, p: Params = DEFAULT_PARAMS) -> float:
    """T_i. Negative evidence decays three times more slowly."""
    dt_days = max(0.0, (now - r.timestamp) / DAY)
    lam = math.log(2.0) / p.half_life_days
    if r.normalized < 0.5:
        lam /= p.negative_half_life_multiplier
    return math.exp(-lam * dt_days)


def anomaly_factor(profile: Optional[RaterProfile], p: Params = DEFAULT_PARAMS) -> float:
    a = profile.anomaly if profile else 0.0
    return 1.0 - min(max(a, 0.0), p.anomaly_cap)


def beta_score(subject: str, context: str, evidence: List[Tuple[float, float]], p: Params = DEFAULT_PARAMS,
               ratings: int = 0, verified: int = 0) -> Score:
    """Beta posterior from (weight, normalized value) pairs, eqs. (2)-(3)."""
    a = p.alpha0 + sum(w * x for w, x in evidence)
    b = p.beta0 + sum(w * (1.0 - x) for w, x in evidence)
    W = sum(w for w, _ in evidence)
    return Score(
        subject=subject,
        context=context,
        mean=a / (a + b),
        lower=beta_ppf(p.lower_bound_quantile, a, b),
        confidence=W / (W + p.alpha0 + p.beta0),
        alpha=a,
        beta=b,
        weight=W,
        ratings=ratings,
        verified_ratings=verified,
    )


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------


def latest_ratings(ratings: Iterable[Rating], now: Optional[float] = None):
    """Latest rating per (rater, subject, context) plus the pair count k."""
    latest: Dict[Tuple[str, str, str], Rating] = {}
    counts: Dict[Tuple[str, str, str], int] = defaultdict(int)
    for r in ratings:
        if now is not None and r.timestamp > now:
            continue
        key = (r.rater, r.subject, r.context)
        counts[key] += 1
        cur = latest.get(key)
        if cur is None or r.timestamp >= cur.timestamp:
            latest[key] = r
    return latest, counts


class ReputationEngine:
    """Deterministic scorer. Same inputs always give the same outputs, so
    anyone can replay the public event log and recompute anchored scores."""

    def __init__(self, params: Params = DEFAULT_PARAMS):
        self.p = params

    # -- weights -----------------------------------------------------------

    def _base_weights(self, latest, counts, profiles, now, credibility) -> Dict[Key, List[WeightedRating]]:
        p = self.p
        by_subject: Dict[Key, List[WeightedRating]] = defaultdict(list)
        for key, r in latest.items():
            prof = profiles.get(r.rater)
            V = p.verified_factor if r.verified else p.unverified_factor
            T = time_factor(r, now, p)
            C = credibility.get(r.rater, p.credibility_initial)
            S = assurance(prof, p)
            A = anomaly_factor(prof, p)
            k = counts[key]
            pair = 1.0 / math.sqrt(k)
            w = V * T * C * S * A * pair
            by_subject[(r.subject, r.context)].append(
                WeightedRating(r, w, {"V": V, "T": T, "C": C, "S": S, "1-A": A, "k^-1/2": pair})
            )
        # Cap the total unverified weight per subject relative to verified weight.
        for items in by_subject.values():
            w_ver = sum(it.weight for it in items if it.rating.verified)
            w_unv = sum(it.weight for it in items if not it.rating.verified)
            cap = max(p.unverified_cap_ratio * w_ver, p.unverified_cap_floor)
            if w_unv > cap > 0:
                scale = cap / w_unv
                for it in items:
                    if not it.rating.verified:
                        it.weight *= scale
                        it.factors["cap"] = scale
        return by_subject

    def credibility(self, ratings: Iterable[Rating], profiles: Dict[str, RaterProfile], now: float) -> Dict[str, float]:
        """C_j via lagged, leave-one-out agreement (Jacobi iterations)."""
        p = self.p
        latest, counts = latest_ratings(ratings, now)
        raters = {r.rater for r in latest.values()}
        cred = {j: p.credibility_initial for j in raters}
        prior_a = p.credibility_initial * p.credibility_prior_strength
        prior_b = (1.0 - p.credibility_initial) * p.credibility_prior_strength

        for _ in range(p.credibility_iterations):
            by_subject = self._base_weights(latest, counts, profiles, now, cred)
            succ: Dict[str, float] = defaultdict(float)
            tot: Dict[str, float] = defaultdict(float)
            for items in by_subject.values():
                sum_wx = sum(it.weight * it.rating.normalized for it in items)
                sum_w = sum(it.weight for it in items)
                for it in items:
                    # Leave this rater out of the consensus they are judged against.
                    wo = sum_w - it.weight
                    if wo <= 1e-12:
                        continue
                    a = p.alpha0 + (sum_wx - it.weight * it.rating.normalized)
                    b = p.beta0 + (wo - (sum_wx - it.weight * it.rating.normalized))
                    consensus = a / (a + b)
                    kappa = wo / (wo + p.alpha0 + p.beta0)
                    agreement = 1.0 - abs(it.rating.normalized - consensus)
                    succ[it.rating.rater] += kappa * agreement
                    tot[it.rating.rater] += kappa
            new = {}
            for j in raters:
                c = (prior_a + succ[j]) / (prior_a + prior_b + tot[j])
                new[j] = min(p.credibility_max, max(p.credibility_min, c))
            cred = new  # lagged: next iteration uses this iteration's values
        return cred

    def weighted(self, ratings: Iterable[Rating], profiles: Dict[str, RaterProfile], now: float,
                 credibility: Optional[Dict[str, float]] = None) -> Dict[Key, List[WeightedRating]]:
        ratings = list(ratings)
        if credibility is None:
            credibility = self.credibility(ratings, profiles, now)
        latest, counts = latest_ratings(ratings, now)
        return self._base_weights(latest, counts, profiles, now, credibility)

    def scores(self, ratings: Iterable[Rating], profiles: Dict[str, RaterProfile], now: float,
               credibility: Optional[Dict[str, float]] = None) -> Dict[Key, Score]:
        by_subject = self.weighted(ratings, profiles, now, credibility)
        out = {}
        for (subj, ctx), items in by_subject.items():
            out[(subj, ctx)] = beta_score(
                subj, ctx, [(it.weight, it.rating.normalized) for it in items], self.p,
                ratings=len(items), verified=sum(1 for it in items if it.rating.verified),
            )
        return out

    def score(self, subject: str, context: str, ratings, profiles, now, credibility=None) -> Score:
        s = self.scores(ratings, profiles, now, credibility).get((subject, context))
        return s if s is not None else beta_score(subject, context, [], self.p)
