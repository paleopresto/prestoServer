"""dedup.py must make the decisions presto-recipes' dedup.R makes.

The expected outputs come from running dedup.R on the fixtures
(tests/parity/run_r.R); regenerate them when dedup.R changes.
"""

import json
import os

import numpy as np
import pandas as pd
import pytest

import dedup

FIXTURES = os.path.join(os.path.dirname(__file__), "parity", "fixtures")
CASES = sorted(d for d in os.listdir(FIXTURES) if os.path.isdir(os.path.join(FIXTURES, d)))
NUMERIC = ["km", "n", "r", "r_diff", "rmse", "rmse_diff", "overlap_frac", "frac1", "frac2", "same_frac"]
EXACT = ["cross", "identical", "duplicate", "tier", "same_doi", "shared_compilation", "rule", "keep1", "keep2", "pair_rule", "review"]


def read(case, name):
    return pd.read_csv(os.path.join(FIXTURES, case, name), keep_default_na=False, na_values=["NA"])


def run(case):
    with open(os.path.join(FIXTURES, case, "options.json")) as f:
        o = json.load(f)
    pool = read(case, "pool.csv")
    for c in pool.columns:
        if pool[c].dtype == object:
            pool[c] = pool[c].where(pool[c].notna(), None)
    prior = read(case, "prior.csv")
    return dedup.dedup_pool(
        pool, read(case, "points.csv.gz"), read(case, "compilations.csv"), read(case, "publications.csv"),
        read(case, "interpretations.csv"), prior if len(prior) else None,
        prefer_units=o.get("prefer_units") or (), syntheses=o.get("syntheses") or (),
        curated=o.get("curated") or (), opt=o.get("opt"), same_site=o.get("same_site") or (),
        prefer_annual=bool(o.get("prefer_annual")))


def norm(v):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return None
    if isinstance(v, (bool, np.bool_)):
        return bool(v)
    if isinstance(v, str) and v in ("TRUE", "FALSE"):
        return v == "TRUE"
    return v


@pytest.mark.parametrize("case", CASES)
def test_pairs_match_r(case):
    pairs, _ = run(case)
    want = read(case, "expected_pairs.csv")
    assert len(pairs) == len(want)
    if not len(want):
        return
    key = lambda df: df["TSid1"] + "~" + df["TSid2"]
    got = pairs.set_index(key(pairs))
    want = want.set_index(key(want))
    assert set(got.index) == set(want.index), "the same pairs, oriented the same way"
    got = got.loc[want.index]
    for c in NUMERIC:
        g, w = got[c].astype(float).to_numpy(), want[c].astype(float).to_numpy()
        assert np.array_equal(np.isnan(g), np.isnan(w)), c
        ok = ~np.isnan(w)
        np.testing.assert_allclose(g[ok], w[ok], rtol=1e-9, atol=1e-12, err_msg=c)
    for c in EXACT:
        g = [norm(v) for v in got[c]]
        w = [norm(v) for v in want[c]]
        bad = [(i, a, b) for i, a, b in zip(want.index, g, w) if a != b]
        assert not bad, f"{c}: {len(bad)} differ, e.g. {bad[:5]}"
    # Group labels depend on pair order, which differs (R splits candidates by
    # sorted key); the same pairs must share a group.
    g = [norm(v) for v in got["group"]]
    w = [norm(v) for v in want["group"]]
    assert [x is None for x in g] == [x is None for x in w], "group"
    assert len({(a, b) for a, b in zip(g, w) if a is not None}) == len({b for b in w if b is not None})         == len({a for a in g if a is not None}), "group"


@pytest.mark.parametrize("case", CASES)
def test_pool_matches_r(case):
    _, pool = run(case)
    want = read(case, "expected_pool.csv").set_index("TSid")
    got = pool.set_index("TSid").loc[want.index]
    assert [bool(v) for v in got["dedup_keep"]] == [norm(v) for v in want["dedup_keep"]]
    assert [norm(v) for v in got["dedup_rule"]] == [norm(v) for v in want["dedup_rule"]]
