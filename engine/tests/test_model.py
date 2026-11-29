"""Unit tests for the scoring engine. The worked examples are the ones in
paper Section V-C and must reproduce the published numbers exactly."""

import math

import pytest

from chaintrust_engine import (
    DAY,
    DEFAULT_PARAMS,
    Rating,
    RaterProfile,
    ReputationEngine,
    assurance,
    beta_cdf,
    beta_ppf,
    beta_score,
)
from chaintrust_engine.baselines import simple_average
from chaintrust_engine.detector import analyze

NOW = 1000 * DAY


def stake_for_assurance(S):
    """Inverse of S = ln(1 + s/s0) / ln(1 + K)."""
    p = DEFAULT_PARAMS
    return p.stake_s0 * ((1 + p.stake_k) ** S - 1)


def test_assurance_function():
    assert assurance(None) == 0.05
    assert assurance(RaterProfile()) == 0.05
    assert assurance(RaterProfile(credential=True)) == 0.7
    assert assurance(RaterProfile(stake=0.01)) == pytest.approx(math.log(2) / math.log(11))
    assert assurance(RaterProfile(stake=100)) == 1.0  # hard cap: wealth cannot dominate
    assert assurance(RaterProfile(stake=stake_for_assurance(0.5))) == pytest.approx(0.5)


def test_worked_example_honest_subject():
    """Three verified raters give 5, 4, 5 stars with w = 0.4 each -> R = 0.656."""
    s05 = stake_for_assurance(0.5)
    profiles = {r: RaterProfile(stake=s05) for r in ("a", "b", "c")}
    ratings = [
        Rating("a", "u", 5, NOW, verified=True),
        Rating("b", "u", 4, NOW, verified=True),
        Rating("c", "u", 5, NOW, verified=True),
    ]
    sc = ReputationEngine().score("u", "default", ratings, profiles, NOW, credibility={"a": 0.8, "b": 0.8, "c": 0.8})
    assert sc.alpha == pytest.approx(2.1)
    assert sc.beta == pytest.approx(1.1)
    assert round(sc.mean, 3) == 0.656


def test_worked_example_inflation_attack():
    """Two verified 1-star ratings plus ten flagged unverified Sybils -> R = 0.364;
    a simple average of the same twelve ratings gives 4.33 stars."""
    s05, s01 = stake_for_assurance(0.5), stake_for_assurance(0.1)
    profiles = {"h1": RaterProfile(stake=s05), "h2": RaterProfile(stake=s05)}
    cred = {"h1": 0.8, "h2": 0.8}
    ratings = [Rating("h1", "u", 1, NOW, True), Rating("h2", "u", 1, NOW, True)]
    for i in range(10):
        sid = f"s{i}"
        profiles[sid] = RaterProfile(stake=s01, anomaly=0.5)
        cred[sid] = 0.3
        ratings.append(Rating(sid, "u", 5, NOW, False))

    eng = ReputationEngine()
    sc = eng.score("u", "default", ratings, profiles, NOW, credibility=cred)
    assert sc.alpha == pytest.approx(1.03)
    assert sc.beta == pytest.approx(1.8)
    assert round(sc.mean, 3) == 0.364

    avg = simple_average(ratings, profiles, NOW)[("u", "default")]
    assert round(1 + 4 * avg, 2) == 4.33

    # Without the anomaly flag R = 0.371: most protection comes from V, C and S.
    for i in range(10):
        profiles[f"s{i}"] = RaterProfile(stake=s01, anomaly=0.0)
    assert round(eng.score("u", "default", ratings, profiles, NOW, credibility=cred).mean, 3) == 0.371


def test_worked_example_decay_toward_prior():
    """One verified 5-star rating with w = 0.4: R = 0.583, kappa = 0.167;
    after 180 days (two half-lives) w = 0.1, R = 0.524, kappa = 0.048."""
    s05 = stake_for_assurance(0.5)
    profiles = {"a": RaterProfile(stake=s05)}
    eng = ReputationEngine()
    r = [Rating("a", "u", 5, NOW, True)]
    fresh = eng.score("u", "default", r, profiles, NOW, credibility={"a": 0.8})
    assert round(fresh.mean, 3) == 0.583
    assert round(fresh.confidence, 3) == 0.167
    old = eng.score("u", "default", r, profiles, NOW + 180 * DAY, credibility={"a": 0.8})
    assert old.weight == pytest.approx(0.1)
    assert round(old.mean, 3) == 0.524
    assert round(old.confidence, 3) == 0.048
    # The score drifts toward 0.5, never toward zero.
    ancient = eng.score("u", "default", r, profiles, NOW + 5000 * DAY, credibility={"a": 0.8})
    assert 0.5 <= ancient.mean < old.mean


def test_negative_evidence_lasts_longer():
    profiles = {"a": RaterProfile(stake=1), "b": RaterProfile(stake=1)}
    eng = ReputationEngine()
    good = eng.weighted([Rating("a", "u", 5, 0)], profiles, 90 * DAY, credibility={"a": 1})
    bad = eng.weighted([Rating("b", "v", 1, 0)], profiles, 90 * DAY, credibility={"b": 1})
    assert good[("u", "default")][0].factors["T"] == pytest.approx(0.5)
    assert bad[("v", "default")][0].factors["T"] == pytest.approx(0.5 ** (1 / 3))


def test_only_latest_rating_counts_and_pairs_are_damped():
    profiles = {"a": RaterProfile(stake=1)}
    ratings = [Rating("a", "u", 1, NOW - 10), Rating("a", "u", 5, NOW - 5), Rating("a", "u", 5, NOW)]
    w = ReputationEngine().weighted(ratings, profiles, NOW, credibility={"a": 1})[("u", "default")]
    assert len(w) == 1
    assert w[0].rating.stars == 5
    assert w[0].factors["k^-1/2"] == pytest.approx(1 / math.sqrt(3))


def test_unverified_weight_is_capped():
    p = DEFAULT_PARAMS
    profiles = {f"x{i}": RaterProfile(stake=100) for i in range(50)}
    ratings = [Rating(f"x{i}", "u", 5, NOW, False) for i in range(50)]
    sc = ReputationEngine().score("u", "default", ratings, profiles, NOW, credibility={f"x{i}": 1 for i in range(50)})
    assert sc.weight == pytest.approx(p.unverified_cap_floor)


def test_empty_subject_is_the_prior():
    sc = beta_score("u", "default", [])
    assert sc.mean == 0.5 and sc.confidence == 0
    assert sc.lower == pytest.approx(0.1, abs=1e-6)  # 10th percentile of Beta(1,1)


def test_lower_bound_rewards_more_evidence():
    few = beta_score("u", "c", [(1.0, 1.0)])
    many = beta_score("u", "c", [(1.0, 1.0)] * 20)
    assert many.lower > few.lower
    assert few.lower < few.mean


def test_beta_functions_against_closed_forms():
    # Beta(1,1) is uniform; Beta(2,1) has CDF x^2.
    assert beta_cdf(0.3, 1, 1) == pytest.approx(0.3)
    assert beta_cdf(0.6, 2, 1) == pytest.approx(0.36)
    assert beta_ppf(0.36, 2, 1) == pytest.approx(0.6, abs=1e-8)
    assert beta_ppf(0.1, 3.5, 2.2) == pytest.approx(0.352182, abs=1e-5)  # scipy reference


def test_credibility_separates_honest_raters_from_sybils():
    profiles = {}
    ratings = []
    for i in range(12):
        profiles[f"h{i}"] = RaterProfile(stake=0.05)
        for s in range(6):
            ratings.append(Rating(f"h{i}", f"p{s}", 2 if s == 0 else 4, NOW - s * DAY, True))
    for i in range(8):
        profiles[f"s{i}"] = RaterProfile(stake=0.01)
        ratings.append(Rating(f"s{i}", "p0", 5, NOW, False))
    cred = ReputationEngine().credibility(ratings, profiles, NOW)
    honest = sum(cred[f"h{i}"] for i in range(12)) / 12
    sybil = sum(cred[f"s{i}"] for i in range(8)) / 8
    assert honest > 0.6
    # A single disagreeing rating moves a rater only a little from the 0.3
    # start (prior strength 2), but Sybils still end far below honest raters.
    assert sybil < 0.32
    assert sybil < honest / 2
    assert all(DEFAULT_PARAMS.credibility_min <= c <= 1 for c in cred.values())


def test_engine_is_deterministic():
    profiles = {"a": RaterProfile(stake=0.02), "b": RaterProfile(credential=True)}
    ratings = [Rating("a", "u", 4, NOW, True), Rating("b", "u", 2, NOW - DAY, False), Rating("a", "v", 5, NOW, True)]
    eng = ReputationEngine()
    assert eng.scores(ratings, profiles, NOW) == eng.scores(list(reversed(ratings)), profiles, NOW)


def test_detector_flags_a_mutual_rating_ring():
    ratings = []
    ring = [f"r{i}" for i in range(6)]
    for a in ring:
        for b in ring:
            if a != b:
                ratings.append(Rating(a, b, 5, NOW - 0.1 * DAY, False))
    for i in range(10):
        ratings.append(Rating(f"h{i}", f"p{i % 3}", 4, NOW - i * 5 * DAY, True))
    rep = analyze(ratings, NOW)
    assert all(rep[r].state in ("B", "C") for r in ring)
    assert all(rep[f"h{i}"].state == "A" for i in range(10))
    assert max(r.risk for r in rep.values()) <= 0.8


def test_detector_does_not_flag_honest_buyers_who_rate_together():
    # 10 buyers join together and all rate the same 3 stalls in one burst,
    # but every rating comes from a confirmed order.
    ratings = [Rating(f"h{i}", f"p{s}", 4, NOW - 0.01 * i * DAY, True) for i in range(10) for s in range(3)]
    rep = analyze(ratings, NOW)
    assert all(r.state == "A" for r in rep.values())
