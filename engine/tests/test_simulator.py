from chaintrust_engine import simulator as sim
from chaintrust_engine.simulator import WorldConfig, honest_world, sybil_inflation, wilcoxon_signed_rank


def test_worlds_are_reproducible_and_share_honest_history():
    cfg = WorldConfig()
    a = honest_world(7, cfg, {"P0": 0.2})
    b = honest_world(7, cfg, {"P0": 0.2})
    assert a.ratings == b.ratings
    attacked = sybil_inflation(a, 7, 30)
    assert attacked.ratings[: len(a.ratings)] == a.ratings  # same honest history
    assert len(attacked.ratings) == len(a.ratings) + 30
    assert honest_world(8, cfg, {}).ratings != a.ratings


def test_attacked_provider_gets_reduced_traffic():
    w = honest_world(1, WorldConfig(), {"P0": 0.2})
    per = {}
    for r in w.ratings:
        per[r.subject] = per.get(r.subject, 0) + 1
    others = sum(v for k, v in per.items() if k != "P0") / (len(per) - 1)
    assert per["P0"] < 0.6 * others


def test_proposed_engine_resists_sybil_inflation_better_than_simple_average():
    res = sim.run_sybil(seeds=3, sizes=(30,))["results"]["30"]
    assert res["proposed_mean"]["mean"] < 0.2 * res["simple"]["mean"]
    assert res["proposed_lb"]["mean"] < res["simple"]["mean"]


def test_exact_wilcoxon():
    # All 30 paired differences positive: exact two-sided p = 2 / 2^30.
    a = [float(i + 2) for i in range(30)]
    b = [1.0] * 30
    assert abs(wilcoxon_signed_rank(a, b) - 2 / 2 ** 30) < 1e-15
    assert wilcoxon_signed_rank([1, 2, 3], [1, 2, 3]) == 1.0
