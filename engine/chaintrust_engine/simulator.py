"""Seeded attack-simulation laboratory (paper Section VI).

Every world is reproducible from its seed. Honest behaviour comes from a
random stream that is independent of the attack stream, so for one seed the
clean and the attacked worlds share exactly the same honest history and the
difference between them is the attack's effect.

All numbers here are modelling assumptions, not data from a real platform.
"""

from __future__ import annotations

import math
import random
import statistics
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from .baselines import BASELINES
from .model import DAY, DEFAULT_PARAMS, Params, Rating, RaterProfile, ReputationEngine

CTX = "default"
METHODS = ["simple", "weighted", "time_decay", "stake_weighted", "proposed_mean", "proposed_lb"]
METHOD_LABELS = {
    "simple": "Simple avg.",
    "weighted": "Weighted avg.",
    "time_decay": "Time-decay",
    "stake_weighted": "Stake-weighted",
    "proposed_mean": "Proposed (mean)",
    "proposed_lb": "Proposed (LB)",
}


@dataclass
class WorldConfig:
    consumers: int = 150
    providers: int = 30
    days: int = 180
    interaction_every_days: float = 14.0  # mean gap between a consumer's interactions
    noise_sigma: float = 0.12
    token_share: float = 0.9
    attacked_traffic: float = 0.3  # attacked providers receive 30% of normal honest traffic
    # stake/credential distribution of honest consumers: (share, stake, credential)
    consumer_mix: Tuple[Tuple[float, float, bool], ...] = (
        (0.20, 0.0, False),
        (0.35, 0.01, False),
        (0.20, 0.05, False),
        (0.10, 0.2, False),
        (0.15, 0.0, True),
    )


@dataclass
class World:
    ratings: List[Rating]
    profiles: Dict[str, RaterProfile]
    quality: Dict[str, float]
    now: float
    targets: List[str] = field(default_factory=list)


def _draw_profile(rng: random.Random, cfg: WorldConfig) -> RaterProfile:
    x = rng.random()
    acc = 0.0
    for share, stake, cred in cfg.consumer_mix:
        acc += share
        if x <= acc:
            return RaterProfile(stake=stake, credential=cred)
    share, stake, cred = cfg.consumer_mix[-1]
    return RaterProfile(stake=stake, credential=cred)


def stars_for(quality: float, rng: random.Random, sigma: float) -> int:
    return int(min(5, max(1, round(1 + 4 * (quality + rng.gauss(0.0, sigma))))))


def honest_world(seed: int, cfg: WorldConfig, attacked: Dict[str, float]) -> World:
    """attacked maps provider id -> forced latent quality for attacked targets."""
    rng = random.Random(f"honest-{seed}")
    providers = [f"P{i}" for i in range(cfg.providers)]
    quality = {p: rng.random() for p in providers}
    quality.update(attacked)
    traffic = [cfg.attacked_traffic if p in attacked else 1.0 for p in providers]

    profiles: Dict[str, RaterProfile] = {}
    ratings: List[Rating] = []
    p_daily = 1.0 / cfg.interaction_every_days
    for c in range(cfg.consumers):
        cid = f"C{c}"
        profiles[cid] = _draw_profile(rng, cfg)
        for day in range(cfg.days):
            if rng.random() < p_daily:
                prov = rng.choices(providers, weights=traffic)[0]
                ts = (day + rng.random()) * DAY
                ratings.append(Rating(cid, prov, stars_for(quality[prov], rng, cfg.noise_sigma), ts,
                                      verified=rng.random() < cfg.token_share, context=CTX))
    return World(ratings, profiles, quality, now=cfg.days * DAY, targets=list(attacked))


# ---------------------------------------------------------------------------
# Attacks
# ---------------------------------------------------------------------------


def sybil_inflation(world: World, seed: int, n: int, token_share: float = 0.0, stake: float = 0.01,
                    window_days: float = 30.0) -> World:
    """Attack 1: n fresh identities each give the target 5 stars."""
    rng = random.Random(f"attack-sybil-{seed}-{n}")
    ratings = list(world.ratings)
    profiles = dict(world.profiles)
    target = world.targets[0]
    for i in range(n):
        sid = f"S{i}"
        profiles[sid] = RaterProfile(stake=stake)
        ts = world.now - rng.random() * window_days * DAY
        ratings.append(Rating(sid, target, 5, ts, verified=rng.random() < token_share, context=CTX))
    return World(ratings, profiles, world.quality, world.now, world.targets)


def collusion_ring(world: World, seed: int, ring_size: int = 10, stake: float = 0.01,
                   window_days: float = 60.0) -> World:
    """Attack 2: a ring of accounts (including the target providers) rate
    every target 5 stars and each other, without interaction tokens."""
    rng = random.Random(f"attack-ring-{seed}-{ring_size}")
    ratings = list(world.ratings)
    profiles = dict(world.profiles)
    extra = [f"R{i}" for i in range(max(0, ring_size - len(world.targets)))]
    members = list(world.targets) + extra
    for m in members:
        profiles.setdefault(m, RaterProfile(stake=stake))
    for rater in members:
        for subj in members:
            if subj == rater:
                continue
            ts = world.now - rng.random() * window_days * DAY
            ratings.append(Rating(rater, subj, 5, ts, verified=False, context=CTX))
    return World(ratings, profiles, world.quality, world.now, world.targets)


# ---------------------------------------------------------------------------
# Scoring all methods
# ---------------------------------------------------------------------------


def score_all(world: World, params: Params = DEFAULT_PARAMS, now: Optional[float] = None) -> Dict[str, Dict[str, float]]:
    now = world.now if now is None else now
    out: Dict[str, Dict[str, float]] = {}
    for name, fn in BASELINES.items():
        out[name] = {k[0]: v for k, v in fn(world.ratings, world.profiles, now).items()}
    eng = ReputationEngine(params)
    sc = eng.scores(world.ratings, world.profiles, now)
    out["proposed_mean"] = {k[0]: s.mean for k, s in sc.items()}
    out["proposed_lb"] = {k[0]: s.lower for k, s in sc.items()}
    return out


def _empty_score(method: str, params: Params = DEFAULT_PARAMS) -> float:
    if method == "proposed_lb":
        from .betadist import beta_ppf
        return beta_ppf(params.lower_bound_quantile, params.alpha0, params.beta0)
    return 0.5


def get(scores: Dict[str, Dict[str, float]], method: str, subject: str) -> float:
    return scores[method].get(subject, _empty_score(method))


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------


def mean_ci(xs: List[float]) -> Tuple[float, float]:
    m = statistics.fmean(xs)
    if len(xs) < 2:
        return m, 0.0
    return m, 1.96 * statistics.stdev(xs) / math.sqrt(len(xs))


def wilcoxon_signed_rank(a: List[float], b: List[float]) -> float:
    """Two-sided paired Wilcoxon signed-rank p-value (normal approximation
    with tie correction). Adequate for n = 30."""
    d = [x - y for x, y in zip(a, b) if abs(x - y) > 1e-15]
    n = len(d)
    if n == 0:
        return 1.0
    order = sorted(range(n), key=lambda i: abs(d[i]))
    ranks = [0.0] * n
    i = 0
    tie_term = 0.0
    while i < n:
        j = i
        while j + 1 < n and abs(abs(d[order[j + 1]]) - abs(d[order[i]])) < 1e-15:
            j += 1
        r = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[order[k]] = r
        t = j - i + 1
        tie_term += t ** 3 - t
        i = j + 1
    w_plus = sum(r for r, x in zip(ranks, d) if x > 0)
    if n <= 60:
        # Exact null distribution by dynamic programming over (doubled) ranks.
        r2 = [int(round(2 * r)) for r in ranks]
        total = sum(r2)
        dist = [0] * (total + 1)
        dist[0] = 1
        for r in r2:
            for s in range(total, r - 1, -1):
                dist[s] += dist[s - r]
        denom = 2 ** n
        w2 = int(round(2 * w_plus))
        lower = sum(dist[: w2 + 1]) / denom
        upper = sum(dist[w2:]) / denom
        return min(1.0, 2 * min(lower, upper))
    mu = n * (n + 1) / 4
    sigma = math.sqrt(n * (n + 1) * (2 * n + 1) / 24 - tie_term / 48)
    if sigma == 0:
        return 1.0
    z = (w_plus - mu) / sigma
    return math.erfc(abs(z) / math.sqrt(2))


def summarize(per_seed: Dict[str, List[float]], compare_to: str = "proposed_mean") -> Dict[str, dict]:
    out = {}
    for m, xs in per_seed.items():
        mean, ci = mean_ci(xs)
        row = {"mean": mean, "ci95": ci, "label": METHOD_LABELS.get(m, m)}
        if m not in (compare_to, "proposed_lb") and compare_to in per_seed:
            row["p_vs_proposed"] = wilcoxon_signed_rank([abs(x) for x in xs], [abs(x) for x in per_seed[compare_to]])
        out[m] = row
    return out


# ---------------------------------------------------------------------------
# Experiments
# ---------------------------------------------------------------------------

TARGET_QUALITY = 0.2


def run_sybil(seeds: int = 30, sizes=(10, 30, 100), cfg: WorldConfig = WorldConfig(),
              params: Params = DEFAULT_PARAMS, progress: Optional[Callable[[str], None]] = None) -> dict:
    """Table III: average inflation of the target's score."""
    results = {}
    for n in sizes:
        per_seed: Dict[str, List[float]] = {m: [] for m in METHODS}
        for seed in range(seeds):
            clean = honest_world(seed, cfg, {"P0": TARGET_QUALITY})
            attacked = sybil_inflation(clean, seed, n)
            sc, sa = score_all(clean, params), score_all(attacked, params)
            for m in METHODS:
                per_seed[m].append(get(sa, m, "P0") - get(sc, m, "P0"))
        results[str(n)] = summarize(per_seed)
        if progress:
            progress(f"sybil n={n} done")
    return {"experiment": "sybil_inflation", "seeds": seeds, "columns": [str(s) for s in sizes], "results": results}


def run_collusion(seeds: int = 30, ring_sizes=(5, 10, 20), cfg: WorldConfig = WorldConfig(),
                  params: Params = DEFAULT_PARAMS, progress=None) -> dict:
    """Collusion ring: mean inflation across the ring's target providers."""
    targets = {"P0": TARGET_QUALITY, "P1": TARGET_QUALITY, "P2": TARGET_QUALITY}
    results = {}
    for size in ring_sizes:
        per_seed: Dict[str, List[float]] = {m: [] for m in METHODS}
        for seed in range(seeds):
            clean = honest_world(seed, cfg, targets)
            attacked = collusion_ring(clean, seed, size)
            sc, sa = score_all(clean, params), score_all(attacked, params)
            for m in METHODS:
                per_seed[m].append(statistics.fmean(get(sa, m, t) - get(sc, m, t) for t in targets))
        results[str(size)] = summarize(per_seed)
        if progress:
            progress(f"collusion ring={size} done")
    return {"experiment": "collusion_ring", "seeds": seeds, "columns": [str(s) for s in ring_sizes], "results": results}


def run_whitewash(seeds: int = 30, cfg: WorldConfig = WorldConfig(), params: Params = DEFAULT_PARAMS,
                  bad_quality: float = 0.15, newcomer_quality: float = 0.9, progress=None) -> dict:
    """Table V: whitewash gain (WG) and newcomer penalty (NP) after 0 and 3 ratings."""
    cols = ["WG-0", "WG-3", "NP-0", "NP-3"]
    per: Dict[str, Dict[str, List[float]]] = {c: {m: [] for m in METHODS} for c in cols}
    for seed in range(seeds):
        base = honest_world(seed, cfg, {"P0": bad_quality})
        rng = random.Random(f"attack-whitewash-{seed}")
        consumers = [c for c in base.profiles if c.startswith("C")]
        s_old = score_all(base, params)

        def add_ratings(world: World, subject: str, quality: float, k: int) -> World:
            rs = list(world.ratings)
            for i in range(k):
                rater = rng.choice(consumers)
                ts = world.now - (k - i) * 0.5 * DAY
                rs.append(Rating(rater, subject, stars_for(quality, rng, cfg.noise_sigma), ts,
                                 verified=rng.random() < cfg.token_share, context=CTX))
            return World(rs, world.profiles, world.quality, world.now, world.targets)

        w3 = add_ratings(base, "P0-new", bad_quality, 3)
        n3 = add_ratings(base, "NEWCOMER", newcomer_quality, 3)
        s_w3, s_n3 = score_all(w3, params), score_all(n3, params)
        for m in METHODS:
            old = get(s_old, m, "P0")
            per["WG-0"][m].append(_empty_score(m, params) - old)
            per["WG-3"][m].append(get(s_w3, m, "P0-new") - old)
            per["NP-0"][m].append(newcomer_quality - _empty_score(m, params))
            per["NP-3"][m].append(newcomer_quality - get(s_n3, m, "NEWCOMER"))
        if progress and seed % 10 == 9:
            progress(f"whitewash seed {seed + 1}/{seeds}")
    return {
        "experiment": "whitewash_newcomer",
        "seeds": seeds,
        "columns": cols,
        "results": {c: {m: dict(zip(("mean", "ci95"), mean_ci(per[c][m])), label=METHOD_LABELS[m]) for m in METHODS}
                    for c in cols},
    }


def run_clean(seeds: int = 30, cfg: WorldConfig = WorldConfig(), params: Params = DEFAULT_PARAMS,
              checkpoint_days: int = 15, progress=None) -> dict:
    """Clean error (|score - quality| with no attack) and stability (mean
    absolute change of the displayed score between 15-day checkpoints)."""
    err: Dict[str, List[float]] = {m: [] for m in METHODS}
    stab: Dict[str, List[float]] = {m: [] for m in METHODS}
    for seed in range(seeds):
        w = honest_world(seed, cfg, {})
        providers = list(w.quality)
        final = score_all(w, params)
        for m in METHODS:
            err[m].append(statistics.fmean(abs(get(final, m, p) - w.quality[p]) for p in providers))
        prev = None
        changes: Dict[str, List[float]] = {m: [] for m in METHODS}
        for day in range(checkpoint_days, cfg.days + 1, checkpoint_days):
            cur = score_all(w, params, now=day * DAY)
            if prev is not None:
                for m in METHODS:
                    changes[m].extend(abs(get(cur, m, p) - get(prev, m, p)) for p in providers)
            prev = cur
        for m in METHODS:
            stab[m].append(statistics.fmean(changes[m]))
        if progress and seed % 10 == 9:
            progress(f"clean seed {seed + 1}/{seeds}")
    return {
        "experiment": "clean",
        "seeds": seeds,
        "columns": ["clean_error", "stability"],
        "results": {
            "clean_error": {m: dict(zip(("mean", "ci95"), mean_ci(err[m])), label=METHOD_LABELS[m]) for m in METHODS},
            "stability": {m: dict(zip(("mean", "ci95"), mean_ci(stab[m])), label=METHOD_LABELS[m]) for m in METHODS},
        },
    }


def run_stress(seeds: int = 30, cfg: WorldConfig = WorldConfig(), params: Params = DEFAULT_PARAMS, progress=None) -> dict:
    """Table IV-style stress probes on the Sybil attack."""
    probes = [
        ("1000 unverified Sybils", dict(n=1000)),
        ("100 Sybils with tokens", dict(n=100, token_share=1.0)),
        ("100 Sybils, tokens, 0.2 stake", dict(n=100, token_share=1.0, stake=0.2)),
    ]
    out = {}
    for label, kw in probes:
        per: Dict[str, List[float]] = {m: [] for m in METHODS}
        for seed in range(seeds):
            clean = honest_world(seed, cfg, {"P0": TARGET_QUALITY})
            attacked = sybil_inflation(clean, seed, **kw)
            sc, sa = score_all(clean, params), score_all(attacked, params)
            for m in METHODS:
                per[m].append(get(sa, m, "P0") - get(sc, m, "P0"))
        out[label] = {m: dict(zip(("mean", "ci95"), mean_ci(per[m])), label=METHOD_LABELS[m]) for m in METHODS}
        if progress:
            progress(f"stress '{label}' done")
    return {"experiment": "stress", "seeds": seeds, "columns": [p[0] for p in probes], "results": out}


def run_all(seeds: int = 30, progress=None) -> dict:
    return {
        "seeds": seeds,
        "methods": METHODS,
        "labels": METHOD_LABELS,
        "sybil": run_sybil(seeds, progress=progress),
        "collusion": run_collusion(seeds, progress=progress),
        "whitewash": run_whitewash(seeds, progress=progress),
        "clean": run_clean(seeds, progress=progress),
        "stress": run_stress(seeds, progress=progress),
    }
