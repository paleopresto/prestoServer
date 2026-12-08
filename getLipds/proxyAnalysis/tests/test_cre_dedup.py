"""cre_dedup: how a CRE selection is fed to dedup.py."""

import numpy as np
import pandas as pd
import pytest

import cre_dedup
import dedup
from test_dedup_parity import CASES, read


def test_compilation_names_drop_versions():
    assert cre_dedup.compilation_names("SISAL-LiPD-2_1_1, iso2k-1_1_2") == ["SISAL-LiPD", "iso2k"]
    assert cre_dedup.compilation_names("Pages2kTemperature-2_2_0") == ["Pages2kTemperature"]
    assert cre_dedup.compilation_names(None) == []


@pytest.mark.parametrize("name,units,values,want", [
    ("year", "yr AD", [1900, 2000], [1900, 2000]),
    ("year", "yr BP", [-60, 3416], [2010, 1950 - 3416]),          # NETibet.Liu.2025
    ("age", "yr AD", [-398, 2008], [-398, 2008]),                 # CentralEurope.Buentgen.2011
    ("age", "yr AD", [100, 32086], [1850, 1950 - 32086]),         # E5.Daniels.2021: AD only when <= 2100
    ("age", "ka", [0.5, 10], [1450, -8050]),
    ("age", "yr BP", [0, 100], [1950, 1850]),
    ("age14C", "yr 14C BP", [1000], [950]),
])
def test_axis_years(name, units, values, want):
    np.testing.assert_allclose(cre_dedup.axis_years(name, units, values), want)


def test_record_points_prefers_year_axis_of_own_table():
    bundle = {
        "dedup_meta": {
            "v": {"table": "t1", "variableName": "d18O"},
            "a": {"table": "t1", "variableName": "age", "units": "yr BP"},
            "y": {"table": "t1", "variableName": "year", "units": "yr AD"},
            "y2": {"table": "t2", "variableName": "year", "units": "yr AD"},
        },
        "series": {"v": [1.0, None, 3.0], "a": [50, 40, 30], "y": [1900, 1910, 1920], "y2": [0, 1, 2]},
    }
    years, vals = cre_dedup.record_points("v", bundle)
    assert years.tolist() == [1900, 1920] and vals.tolist() == [1.0, 3.0]


@pytest.mark.parametrize("case", CASES)
def test_needed_tsids_cover_every_pair_and_collapse(case):
    """Records fetched for a run are chosen from metadata alone; they must
    include every record dedup.R actually paired or collapsed."""
    import json, os
    from test_dedup_parity import FIXTURES
    with open(os.path.join(FIXTURES, case, "options.json")) as f:
        o = json.load(f)
    pool = read(case, "pool.csv")
    opt = {**dedup.DEFAULTS, **(o.get("opt") or {})}
    need = cre_dedup.needed_tsids(pool, opt)
    pairs = read(case, "expected_pairs.csv")
    used = set(pairs["TSid1"]) | set(pairs["TSid2"]) if len(pairs) else set()
    want = read(case, "expected_pool.csv")
    used |= set(want["TSid"][want["dedup_rule"] == "within-dataset"])
    # Synthesis and same-site rules are presto-recipes config, not CRE settings.
    if not o.get("syntheses"):
        assert used <= need


def test_curated_tsids_reads_the_profiles_pool():
    adm = pd.DataFrame({"TSid": ["a", "b", "c"], "pool": ["cfr_annual", "temp12k", "cfr_annual"]})
    assert cre_dedup.curated_tsids(adm, cre_dedup.profile_for("LMR")) == {"a", "c"}
    assert cre_dedup.curated_tsids(adm, cre_dedup.profile_for("holocene_da")) == {"b"}
    assert cre_dedup.curated_tsids(None, cre_dedup.profile_for("LMR")) == set()


def test_curated_record_wins_within_dataset():
    pool = cre_dedup.pool_from_records([
        dict(tsid=t, datasetId="D", variableName="d18O", proxy="d18O", archiveType="Coral",
             lat=0, lon=0, seasonality="annual") for t in ("long", "short")])
    pool["n_win"] = [200, 50]
    assert dedup.collapse_within_dataset(pool) == ["short"]
    assert dedup.collapse_within_dataset(pool, curated={"short"}) == ["long"]
