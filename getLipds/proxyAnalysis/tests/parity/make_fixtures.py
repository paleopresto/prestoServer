"""Write the synthetic inputs for the dedup parity tests.

Each case is a directory under fixtures/ holding the tables dedup_pool reads
(pool, points, compilations, publications, interpretations, prior) and
options.json. run_r.R then runs presto-recipes' dedup.R on each and writes
expected_pairs.csv and expected_pool.csv beside them.

Sites are built with copies of one record in the forms the rules distinguish:
identical, noisy, truncated (subset), adjacent (complementary), partly
overlapping, re-dated, recollected, relabeled and rescaled. Missing values are
written as NA so R and pandas read them alike.

    python tests/parity/make_fixtures.py
"""

import json
import math
import os
import shutil

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "fixtures")


class Builder:
    def __init__(self, seed):
        self.rng = np.random.default_rng(seed)
        self.pool, self.points, self.comps, self.pubs, self.interps, self.prior = [], [], [], [], [], []
        self.n = 0

    def tsid(self):
        self.n += 1
        return f"ts{self.n:04d}"

    def dataset(self, name, year=None, doi=None, title=None, comps=()):
        ds = f"ds_{name}"
        self.pubs.append(dict(datasetId=ds, year=year, doi=doi, title=title))
        return ds

    def record(self, ds, name, lat, lon, years, values, archive="Wood", proxy="ring width",
               variable="trsgi", units="unitless", season=None, primary=None, comps=(),
               site=None, interp=None, tsid=None, table="t1"):
        t = tsid or self.tsid()
        self.pool.append(dict(TSid=t, datasetId=ds, tableId=f"{ds}.{table}", variableName=variable,
                              units=units, proxy=proxy, primaryTimeseries=primary, dataSetName=name,
                              siteName=site or name.split(".")[0], archiveType=archive, lat=lat, lon=lon,
                              seasonality=season))
        # Rounded so the CSVs stay small and both readers see the same numbers.
        years = np.round(np.asarray(years, float), 2)
        values = np.round(np.asarray(values, float), 5)
        for y, v in zip(years, values):
            self.points.append(dict(TSid=t, year=y, value=v))
        for c in comps:
            self.comps.append(dict(TSid=t, compilation=c, inThisCompilation=True))
        for it in (interp if interp is not None else [dict(scope="climate", variable="T", direction="positive",
                                                           seasonality=season)]):
            self.interps.append(dict(TSid=t, **it))
        return t

    def series(self, n, phi=0.7, scale=1.0):
        e = self.rng.normal(0, scale, n)
        x = np.empty(n)
        x[0] = e[0]
        for i in range(1, n):
            x[i] = phi * x[i - 1] + e[i]
        return x

    def sediment_years(self, start, end, mean_step):
        y = [start]
        while y[-1] < end:
            y.append(y[-1] + self.rng.uniform(0.5, 1.5) * mean_step)
        return np.array(y)

    def write(self, name, options):
        d = os.path.join(OUT, name)
        os.makedirs(d, exist_ok=True)
        windows = {}
        pts = pd.DataFrame(self.points, columns=["TSid", "year", "value"])
        for t, g in pts.groupby("TSid"):
            y = np.sort(g["year"].unique())
            windows[t] = (len(y), (y[-1] - y[0]) if len(y) > 1 else 0.0)
        pool = pd.DataFrame(self.pool)
        pool["n_win"] = [windows[t][0] for t in pool["TSid"]]
        pool["span_win"] = [windows[t][1] for t in pool["TSid"]]
        tables = dict(pool=pool, points=pts,
                      compilations=pd.DataFrame(self.comps, columns=["TSid", "compilation", "inThisCompilation"]),
                      publications=pd.DataFrame(self.pubs, columns=["datasetId", "year", "doi", "title"]),
                      interpretations=pd.DataFrame(self.interps, columns=["TSid", "scope", "variable", "direction", "seasonality"]),
                      prior=pd.DataFrame(self.prior, columns=["TSid1", "TSid2", "keep1", "keep2", "decision_type", "source"]))
        tables["publications"]["year"] = tables["publications"]["year"].astype("Int64")
        for k, v in tables.items():
            f = f"{k}.csv.gz" if k == "points" else f"{k}.csv"
            v.to_csv(os.path.join(d, f), index=False, na_rep="NA")
        with open(os.path.join(d, "options.json"), "w") as f:
            json.dump(options, f, indent=2)


def offset(lat, lon, km, bearing=45):
    b = math.radians(bearing)
    return lat + km * math.cos(b) / 111.0, lon + km * math.sin(b) / (111.0 * math.cos(math.radians(lat)))


def random_sites(B, n_sites, lat0=-60, lat1=70):
    """Sites holding an original record and copies of it."""
    kinds = ["identical", "noisy", "subset", "complement", "partial", "redated", "recollect",
             "relabel", "rescale", "distinct", "version_far", "season", "nolabel", "doi_copy"]
    for s in range(n_sites):
        lat, lon = B.rng.uniform(lat0, lat1), B.rng.uniform(-170, 170)
        annual = B.rng.random() < 0.55
        if annual:
            arch, proxy, var, units = ("Coral", "d18O", "d18O", "permil") if B.rng.random() < 0.4 else \
                ("Wood", "ring width", "trsgi", "unitless")
            y0 = int(B.rng.integers(1600, 1950))
            years = np.arange(y0, 2001, dtype=float)
        else:
            arch, proxy, var, units = ("LakeSediment", "pollen", "temperature", "degC") if B.rng.random() < 0.5 else \
                ("MarineSediment", "alkenone", "temperature", "degC")
            years = B.sediment_years(float(B.rng.integers(-12000, -6000)), 1900.0, float(B.rng.choice([40, 80, 150])))
        vals = B.series(len(years))
        comps0 = list(B.rng.choice(["Pages2kTemperature", "iso2k", "CoralHydro2k", "Temp12k", "SISAL", "testComp"],
                                   size=int(B.rng.integers(0, 3)), replace=False))
        ds0 = B.dataset(f"s{s}a", year=int(B.rng.integers(1990, 2020)),
                        doi=f"10.1000/site{s}" if B.rng.random() < 0.7 else None)
        t0 = B.record(ds0, f"Site{s}.Author.2001", lat, lon, years, vals, arch, proxy, var, units,
                      season=B.rng.choice([None, "annual", "Ann"]), primary=B.rng.random() < 0.5, comps=comps0)
        for c in range(int(B.rng.integers(1, 4))):
            kind = B.rng.choice(kinds)
            yrs, v = years.copy(), vals.copy()
            km = float(B.rng.uniform(0, 7.5))
            pr, va, un, ar, se = proxy, var, units, arch, None
            name = f"Site{s}.Other{c}.20{10 + c}"
            if kind == "noisy":
                v = v + B.rng.normal(0, 0.03, len(v))
            elif kind == "subset":
                k0 = int(len(v) * 0.05)
                yrs, v = yrs[k0:], v[k0:]
            elif kind == "complement":
                k0 = int(len(v) * 0.75)
                yrs, v = yrs[k0:], v[k0:] + B.rng.normal(0, 0.01, len(v) - k0)
                yrs = np.concatenate([yrs, yrs[-1] + np.cumsum(np.full(30, yrs[1] - yrs[0] if len(yrs) > 1 else 1))])
                v = np.concatenate([v, B.series(30)])
            elif kind == "partial":
                k0 = int(len(v) * 0.3)
                yrs, v = yrs[k0:], v[k0:] + B.rng.normal(0, 0.02, len(v) - k0)
                yrs = np.concatenate([yrs, yrs[-1] + np.cumsum(np.full(len(yrs), yrs[1] - yrs[0]))])
                v = np.concatenate([v, B.series(len(v))])
            elif kind == "redated":
                yrs = yrs + B.rng.uniform(-3, 3) * (1 if annual else 20)
                v = v + B.rng.normal(0, 0.2, len(v))
            elif kind == "recollect":
                name = f"Site{s}.Recollection{c}.2019"
                v = v + B.rng.normal(0, 0.03, len(v))
            elif kind == "relabel":
                ar = "GlacierIce" if arch != "GlacierIce" else "Borehole"
            elif kind == "rescale":
                un = "degF" if units == "degC" else "other"
                v = v * 1.8 + 32
            elif kind == "distinct":
                v = B.series(len(v))
            elif kind == "version_far":
                km = float(B.rng.uniform(9, 45))
                v = v + B.rng.normal(0, 0.15 if B.rng.random() < 0.5 else 0.6, len(v))
            elif kind == "season":
                se = "summer"
                v = v + B.rng.normal(0, 0.05, len(v))
            elif kind == "nolabel":
                pr = None
            lt, ln = offset(lat, lon, km, float(B.rng.uniform(0, 360)))
            comps = list(B.rng.choice(["Pages2kTemperature", "iso2k", "CoralHydro2k", "Temp12k", "SISAL", "testComp"],
                                      size=int(B.rng.integers(0, 3)), replace=False))
            if B.rng.random() < 0.15:
                comps = comps0
            doi = (f"10.1000/site{s}" if kind == "doi_copy" or B.rng.random() < 0.2 else
                   (f"https://doi.org/10.1000/SITE{s}" if B.rng.random() < 0.1 else None))
            ds = B.dataset(f"s{s}c{c}", year=int(B.rng.integers(1990, 2025)) if B.rng.random() < 0.9 else None, doi=doi)
            interp = [] if B.rng.random() < 0.2 else [dict(scope=B.rng.choice(["climate", "isotope", "other"]),
                                                          variable=B.rng.choice(["T", None]),
                                                          direction=B.rng.choice(["positive", "negative", None, "weird"]),
                                                          seasonality=B.rng.choice([None, "", "annual"]))]
            t = B.record(ds, name, lt, ln, yrs, v, ar, pr, va, un, season=se, primary=B.rng.random() < 0.5,
                         comps=comps, interp=interp)
            if B.rng.random() < 0.08:
                B.prior.append(dict(TSid1=t, TSid2=t0, keep1=bool(B.rng.random() < 0.5), keep2=True,
                                    decision_type="AUTO", source="DoD2k MNE 2025-12-19"))
            elif B.rng.random() < 0.05:
                B.prior.append(dict(TSid1=t0, TSid2=t, keep1=True, keep2=bool(B.rng.random() < 0.5),
                                    decision_type="MANUAL", source="PReSto review 2026-10-15"))


def targeted(B):
    """Hand-made cases for each rule and for stage 0."""
    # Within-dataset collapse: one dataset, same proxy and season twice; and two
    # unlabeled temperature columns, which are both kept.
    ds = B.dataset("within", 2005, "10.1/w")
    y = np.arange(1500, 2001, dtype=float)
    v = B.series(len(y))
    B.record(ds, "Within.A.2005", 10, 10, y, v, primary=False, table="t2")
    B.record(ds, "Within.A.2005", 10, 10, y[:300], v[:300], primary=True)
    B.record(ds, "Within.A.2005", 10, 10, y, v, proxy=None, variable="temperature", units="degC")
    B.record(ds, "Within.A.2005", 10, 10, y, v + 1, proxy=None, variable="temperature", units="degC", table="t3")
    # Chain: a loses to b, b loses to c, a and c too far apart to be compared.
    y = np.arange(1000, 2001, dtype=float)
    v = B.series(len(y))
    ta = B.record(B.dataset("chainA", 2000), "Chain.A.2000", 40, 40, y[:900], v[:900], comps=["iso2k"])
    tb = B.record(B.dataset("chainB", 2001), "Chain.B.2001", *offset(40, 40, 6, 90), y, v, comps=["Pages2kTemperature"])
    B.record(B.dataset("chainC", 2002), "Chain.C.2002", *offset(40, 40, 12, 90), y, v + 0.001)
    # A PReSto decision on a pair below every tier, and a prior saying drop both.
    y = np.arange(1200, 2001, dtype=float)
    t1 = B.record(B.dataset("p1", 2010), "Prior.One.2010", -20, 100, y, B.series(len(y)))
    t2 = B.record(B.dataset("p2", 2011), "Prior.Two.2011", *offset(-20, 100, 2), y, B.series(len(y)))
    B.prior.append(dict(TSid1=t2, TSid2=t1, keep1=False, keep2=True, decision_type="MANUAL",
                        source="PReSto review 2026-10-15"))
    v = B.series(len(y))
    t3 = B.record(B.dataset("p3", 2010), "Prior.Three.2010", -30, 100, y, v)
    t4 = B.record(B.dataset("p4", 2011), "Prior.Four.2011", *offset(-30, 100, 1), y, v)
    B.prior.append(dict(TSid1=t3, TSid2=t4, keep1=False, keep2=False, decision_type="AUTO", source="DoD2k"))
    # Stage 0: a LegacyClimate synthesis (two seasons, one deferring to a nearby
    # record), pollen copies of one site, and seasonal siblings.
    yr = B.sediment_years(-11000, 1950, 200)
    v = B.series(len(yr))
    for k, (la, lo_) in enumerate([(50, 5), (55, 20)]):
        ds = B.dataset(f"legacy{k}", 2023, None, "LegacyClimate 1.0: a dataset")
        B.record(ds, f"Legacy{k}.Herzschuh.2023", la, lo_, yr, v, "LakeSediment", "pollen", "temperature", "degC",
                 season="annual", primary=True)
        B.record(ds, f"Legacy{k}.Herzschuh.2023", la, lo_, yr, v + 0.5, "LakeSediment", "pollen", "temperature", "degC",
                 season="summer", primary=False, table="t2")
    B.record(B.dataset("nearlegacy", 2010), "NearLegacy.Smith.2010", *offset(50, 5, 3), yr, v + 0.1,
             "LakeSediment", "pollen", "temperature", "degC")
    B.record(B.dataset("pollenT12", 2015), "Lake Elsinore.Kirby.2015", 33.5, -117.3, yr, v,
             "LakeSediment", "pollen", "temperature", "degC", comps=["Temp12k"])
    B.record(B.dataset("pollenOther", 2018), "Elsinore.Other.2018", *offset(33.5, -117.3, 1.5), yr, v + 0.2,
             "LakeSediment", "pollen", "temperature", "degC")
    ds = B.dataset("seasons", 2012)
    B.record(ds, "Seasons.Kaufman.2012", 65, -150, yr, v, "MarineSediment", "alkenone", "temperature", "degC",
             season="Annual")
    B.record(ds, "Seasons.Kaufman.2012", 65, -150, yr, v + 1, "MarineSediment", "alkenone", "temperature", "degC",
             season="summer+", table="t2")
    B.record(ds, "Seasons.Kaufman.2012", 65, -150, yr, v - 1, "MarineSediment", "alkenone", "temperature", "degC",
             season="winterOnly", table="t3")
    # Groups (resolve_groups): three copies whose rules rank a > b > c, with a
    # prior that says c beats a, so the decisions form a cycle. Under DoD2k
    # the cycle is ordered by preference; under a PReSto review (source in
    # lower case) its winner leads.
    y = np.arange(1000, 2001, dtype=float)
    for k, (src, kind) in enumerate([("DoD2k MNE 2025-12-19", "AUTO"), ("presto review 2026-11-01", "MANUAL")]):
        v = B.series(len(y))
        la, lo_ = -45 + 5 * k, 170
        ga = B.record(B.dataset(f"cycA{k}", 2000), f"Cycle{k}.A.2000", la, lo_, y, v)
        B.record(B.dataset(f"cycB{k}", 2001), f"Cycle{k}.B.2001", *offset(la, lo_, 2, 90), y[50:],
                 v[50:] + B.rng.normal(0, 0.01, len(y) - 50))
        gc = B.record(B.dataset(f"cycC{k}", 2002), f"Cycle{k}.C.2002", *offset(la, lo_, 4, 90), y[100:],
                      v[100:] + B.rng.normal(0, 0.01, len(y) - 100))
        B.prior.append(dict(TSid1=ga, TSid2=gc, keep1=False, keep2=True, decision_type=kind, source=src))
    # Two versions of one record that both sit in a PReSto compilation: its
    # membership is ignored, so they are not curator-separated.
    v = B.series(len(y))
    B.record(B.dataset("prestoA", 2005), "PrestoComp.A.2005", 75, -170, y, v, comps=["PReSto2k"])
    B.record(B.dataset("prestoB", 2006), "PrestoComp.B.2006", *offset(75, -170, 3), y, v + B.rng.normal(0, 0.5, len(y)),
             comps=["PReSto2k"])
    # same_site matches the preferred compilation's name in any case.
    B.record(B.dataset("pollenT12b", 2015), "Lake Upper.Kirby.2015", -35, 150, yr, B.series(len(yr)),
             "LakeSediment", "pollen", "temperature", "degC", comps=["TEMP12K"])
    B.record(B.dataset("pollenOtherB", 2018), "Upper.Other.2018", *offset(-35, 150, 0.3), yr, B.series(len(yr)),
             "LakeSediment", "pollen", "temperature", "degC")
    return ta, tb


def main():
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    stage0 = dict(prefer_units=["degC"], prefer_annual=True,
                  syntheses=[dict(publication_title="^LegacyClimate", primary_only=True,
                                  prefer_season="annual", defer_within_km=8)],
                  same_site=[dict(proxy="pollen", prefer_compilation="Temp12k", within_km=0.5, named_within_km=2)])
    for mode in ("compilation", "data"):
        B = Builder(1)
        ta, tb = targeted(B)
        random_sites(B, 120)
        B.write(f"{mode}_mode", dict(opt=dict(prefer=mode), curated=[ta] + [f"ts{k:04d}" for k in range(30, 380, 7)], **stage0))
    B = Builder(2)
    random_sites(B, 200)
    B.write("data_mode_large", dict(opt=dict(prefer="data")))
    B = Builder(3)
    random_sites(B, 80)
    B.write("tuned_thresholds", dict(opt=dict(prefer="data", max_km=5, r=0.85, rmse=0.2, version_km=30)))
    B = Builder(4)
    y = np.arange(1800, 2001, dtype=float)
    B.record(B.dataset("solo", 2000), "Solo.A.2000", 0, 0, y, B.series(len(y)))
    B.record(B.dataset("solo2", 2000), "Solo.B.2000", 30, 30, y, B.series(len(y)))
    B.write("no_candidates", dict(opt=dict(prefer="data")))


if __name__ == "__main__":
    main()
