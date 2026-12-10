"""Deduplication for a CRE selection: dedup.py fed from the CRE's own data.

The compilations are deduplicated by presto-recipes from a pinned LiPDverse
export. The CRE has the lipdverse query table (one row per column, no values)
and per-dataset LiPD files (values and the rest of the metadata), so this
module builds dedup.py's inputs from those:

  pool             query table, plus table, primary flag and site name from LiPD
  points           LiPD values on their table's time axis, as years CE, read
                   the way presto-recipes' pool_points reads the export
  compilations     the query table's paleoData_mostRecentCompilations
  publications     LiPD pub entries
  interpretations  LiPD column interpretations

Only the records that can be in a candidate pair, or that share a dataset,
proxy and season with another record, need their LiPD files: dedup.py drops
records before pairing them and never adds any, so pairs found on the whole
selection's metadata are a superset of those it will test.
"""

import re
from collections import defaultdict

import numpy as np
import pandas as pd

import dedup

# Settings per reconstruction, after the presto-recipes pool each one's
# compilation comes from (pools/config). A custom selection is not a
# compilation, so copies are chosen on the data they hold (prefer = "data"),
# as cfr_annual does. pool names the presto-recipes pool whose curator
# admissions (baselines/curator_admissions.csv) count as curated records.
#
# A recipe is one presto-recipes pool config (pools/config/<name>.yml); the
# user can pick one on the data-cleaning page, e.g. the one that matches the
# compilation they selected.
RECIPES = {
    "cfr_annual": dict(opt=dict(prefer="data"), prefer_units=[], prefer_annual=False, pool="cfr_annual"),
    "pages2k2017": dict(opt=dict(prefer="data"), prefer_units=[], prefer_annual=False, pool="pages2k2017"),
    "temp12k": dict(opt=dict(prefer="data"), prefer_units=["degC"], prefer_annual=True, pool="temp12k"),
}
PROFILES = {"annual": RECIPES["cfr_annual"], "holocene": RECIPES["temp12k"]}
# Keys are presto/reconRegistry.json handles; anything else is "annual".
RECON_PROFILE = {"LMR": "annual", "BayGMST": "annual", "graph_em": "annual", "lipdDownload": "annual",
                 "holocene_da": "holocene", "temp12k": "holocene"}

_TIME_PREF = {"year": 1, "age": 2, "age14c": 3}


def profile_for(recon, recipe=None):
    """The chosen recipe if it is known, else the method's default."""
    if recipe in RECIPES:
        return RECIPES[recipe]
    return PROFILES[RECON_PROFILE.get(recon, "annual")]


def compilation_names(raw):
    """'SISAL-LiPD-2_1_1, iso2k-1_1_2' -> ['SISAL-LiPD', 'iso2k']"""
    if not raw:
        return []
    return [re.sub(r"-\d+(_\d+)*$", "", t.strip()) for t in str(raw).split(",") if t.strip()]


def curated_tsids(admissions, profile):
    """TSids a compilation curator kept for the profile's pool, as presto-recipes'
    read_ledger reads curator_admissions.csv (TSid, pool, source)."""
    if admissions is None:
        return set()
    return set(admissions["TSid"][admissions["pool"] == profile["pool"]])


def pool_from_records(records):
    rows = []
    for r in records:
        rows.append(dict(
            TSid=r["tsid"], datasetId=r.get("datasetId") or r.get("dataSetName"), tableId=None,
            variableName=r.get("variableName"), units=r.get("units"), proxy=r.get("proxy"),
            primaryTimeseries=None, dataSetName=r.get("dataSetName"), siteName=None,
            archiveType=r.get("archiveType"), lat=_num(r.get("lat")), lon=_num(r.get("lon")),
            seasonality=r.get("seasonality"), n_win=np.nan, span_win=np.nan))
    cols = ["TSid", "datasetId", "tableId", "variableName", "units", "proxy", "primaryTimeseries",
            "dataSetName", "siteName", "archiveType", "lat", "lon", "seasonality", "n_win", "span_win"]
    return pd.DataFrame(rows, columns=cols)


def _num(v):
    return np.nan if v is None else float(v)


def full_options(profile, overrides=None):
    return {**dedup.DEFAULTS, **profile["opt"], **(overrides or {})}


def needed_tsids(pool, opt):
    """Records whose values and LiPD metadata the dedup run needs."""
    near = {**opt, "max_km": max(opt["max_km"], opt["version_km"])} if opt["prefer"] == "data" else opt
    ds = dict(zip(pool["TSid"], pool["datasetId"]))
    need = set()
    for a, b, _ in dedup.dedup_candidates(pool, near) + dedup.dedup_cross_candidates(pool, opt):
        if ds[a] != ds[b]:
            need.update((a, b))
    keys = defaultdict(list)
    for t, k in zip(pool["TSid"], dedup._dataset_keys(pool, season=True)):
        keys[k].append(t)
    for k, ts in keys.items():
        if len(ts) > 1:
            need.update(ts)
    return need


def axis_years(axis_name, units, values):
    """An axis's values as years CE, as presto-recipes' pool_points reads them."""
    pref = _TIME_PREF[axis_name.lower()]
    u = (units or "").lower()
    a = np.asarray(values, dtype=float)
    finite = a[np.isfinite(a)]
    ad = bool(re.search(r"\b(ad|ce)\b", u)) and len(finite) > 0 and finite.max() <= 2100
    if pref == 1 and re.search(r"\bbp\b", u):
        return 1950 - a
    if pref == 1 or ad:
        return a
    if "ka" in u or "kyr" in u:
        return 1950 - 1000 * a
    return 1950 - a


def record_points(tsid, bundle):
    """(years, values) for one record from its dataset's cached LiPD bundle."""
    meta = bundle.get("dedup_meta", {})
    series = bundle.get("series", {})
    m = meta.get(tsid)
    if m is None or tsid not in series:
        return None
    # The time axis of the record's own table: year, then age, then age14C.
    axes = [(_TIME_PREF[(am.get("variableName") or "").lower()], k, t, am)
            for k, (t, am) in enumerate(meta.items())
            if t != tsid and am.get("table") == m.get("table")
            and (am.get("variableName") or "").lower() in _TIME_PREF and t in series]
    if not axes:
        return None
    _, _, at, am = min(axes, key=lambda x: (x[0], x[1]))
    raw_a, raw_v = series[at], series[tsid]
    if len(raw_a) != len(raw_v):
        return None
    a = np.array([np.nan if x is None else x for x in raw_a], dtype=float)
    v = np.array([np.nan if x is None else x for x in raw_v], dtype=float)
    y = axis_years(am["variableName"], am.get("units"), a)
    ok = np.isfinite(y) & np.isfinite(v) & (y > -1e6) & (y < 2100)
    return y[ok], v[ok]


def window_metrics(years, window=None):
    """n_win and span_win as presto-recipes' record_metrics computes them."""
    y = np.asarray(years, dtype=float)
    if window:
        y = y[(y >= window[0]) & (y <= window[1])]
    y = np.unique(y)
    return len(y), (float(y[-1] - y[0]) if len(y) > 1 else 0.0)


def build_inputs(records, bundles, need, window=None):
    """dedup.py's tables. bundles: datasetId -> cached LiPD bundle (or None)."""
    pool = pool_from_records(records)
    comp_rows = [dict(TSid=r["tsid"], compilation=c) for r in records for c in compilation_names(r.get("compilation"))]
    pts, interps, missing = [], [], []
    pubs = []
    for ds, b in bundles.items():
        if b:
            for p in b.get("dataset", {}).get("pubs", []):
                pubs.append(dict(datasetId=ds, **p))
    for i, rec in pool.iterrows():
        b = bundles.get(rec.datasetId)
        if b:
            m = b.get("dedup_meta", {}).get(rec.TSid)
            if m:
                pool.at[i, "tableId"] = f"{rec.datasetId}.{m.get('table')}"
                pool.at[i, "primaryTimeseries"] = m.get("primaryTimeseries")
                for it in m.get("interpretations", []):
                    interps.append(dict(TSid=rec.TSid, **it))
            pool.at[i, "siteName"] = b.get("dataset", {}).get("siteName")
        if rec.TSid not in need:
            continue
        p = record_points(rec.TSid, b) if b else None
        if p is None or not len(p[0]):
            missing.append(rec.TSid)
            continue
        n, span = window_metrics(p[0], window)
        pool.at[i, "n_win"], pool.at[i, "span_win"] = n, span
        pts.append(pd.DataFrame({"TSid": rec.TSid, "year": p[0], "value": p[1]}))
    points = pd.concat(pts, ignore_index=True) if pts else pd.DataFrame(columns=["TSid", "year", "value"])
    return dict(
        pool=pool, points=points,
        compilations=pd.DataFrame(comp_rows, columns=["TSid", "compilation"]),
        publications=pd.DataFrame(pubs, columns=["datasetId", "year", "doi", "title"]),
        interpretations=pd.DataFrame(interps, columns=["TSid", "scope", "variable", "direction", "seasonality"]),
        missing=missing)


# What each rule means, for the page and the cleaning report.
RULE_TEXT = {
    "within-dataset": "Another record of the same dataset, proxy and season was kept (the curated copy, "
                      "then the primary time series, then the one with more data).",
    "same-site": "A copy of this site's record from the preferred compilation was kept.",
    "annual-preferred": "An annual record of the same dataset and proxy stands for this site.",
    "cross-dataset": "A duplicate of this record from another dataset was kept.",
    "prior": "A curator already decided this pair",
    "identical": "Same values at every shared time point.",
    "curated": "Only one copy belongs to the reference compilation.",
    "update": "One record is marked as an update or recollection of the other.",
    "subset": "The shorter record lies within the other.",
    "complementary": "They overlap over less than half of the shorter record, so both are kept.",
    "group": "Three or more copies whose pairwise decisions conflict; the group was resolved together "
             "(a Presto review first, then the preferred copy).",
    "partial": "A duplicate by the test, but no rule decides which copy to keep; the one with more data is "
               "suggested. Please review.",
    "version": "Versions of one record (same publication nearby, or r above the duplicate threshold); "
               "the preferred copy was kept.",
    "review": "Possibly versions of one record (correlated within the version distance); both are kept "
              "until you decide.",
}

_KEY_TEXT = {"span": "longer coverage", "n": "more data points", "pubyear": "newer publication",
             "meta": "fuller interpretation metadata", "curated": "curated record",
             "priority": "compilation priority"}


def prefer_key(p1, p2, opt):
    """The criterion on which dedup.prefer decided, or None for a tie."""
    keys = (["span", "n", "pubyear", "meta", "curated", "priority"] if opt["prefer"] == "data"
            else ["curated", "span", "n", "pubyear", "priority"])
    for k in keys:
        a, b = p1[k], p2[k]
        if dedup._na(a) != dedup._na(b):
            return k
        if dedup._na(a) or a == b:
            continue
        if k in ("span", "n") and abs(a - b) <= opt["same_tol"] * max(abs(a), abs(b)):
            continue
        return k
    return None


def _clean(v):
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return None
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return float(v)
    return v


def run(records, bundles, need, profile, overrides=None, prior=None, curated=(), window=None):
    """Deduplicate a selection. Returns a JSON-ready dict."""
    opt = full_options(profile, overrides)
    x = build_inputs(records, bundles, need, window)
    pairs, pool = dedup.dedup_pool(
        x["pool"], x["points"], x["compilations"], x["publications"], x["interpretations"], prior,
        prefer_units=profile["prefer_units"], curated=curated, opt=opt,
        prefer_annual=profile["prefer_annual"])

    meta = dedup._meta_scores(x["interpretations"], set(x["pool"]["TSid"])) if opt["prefer"] == "data" else None
    pubs = x["publications"][x["publications"]["year"].notna()]
    g = pubs.groupby("datasetId")["year"]
    pubyear = g.max().to_dict()
    pref = dedup.preference(x["pool"], x["compilations"], pubyear, opt, meta, set(curated))
    prior_rows = [] if prior is None else list(prior.itertuples(index=False))

    out_pairs = []
    for p in pairs.to_dict("records"):
        if not p["duplicate"]:
            continue
        rule = p["rule"]
        reason = RULE_TEXT.get(rule, "")
        if rule == "prior":
            src = next((q.source for q in prior_rows if {q.TSid1, q.TSid2} == {p["TSid1"], p["TSid2"]}), None)
            reason += f" ({src})." if src else "."
        decided_on = None
        if rule in ("identical", "subset", "version") and p["keep1"] != p["keep2"]:
            decided_on = prefer_key(pref[p["TSid1"]], pref[p["TSid2"]], opt)
            reason += f" Kept for {_KEY_TEXT[decided_on]}." if decided_on else " Equal on every preference; the first was kept."
        out_pairs.append({**{k: _clean(v) for k, v in p.items()}, "reason": reason, "decidedOn": decided_on})

    # Groups: records joined by duplicate pairs.
    parent = {}

    def find(a):
        parent.setdefault(a, a)
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for p in out_pairs:
        parent[find(p["TSid1"])] = find(p["TSid2"])
    members = defaultdict(list)
    for p in out_pairs:
        for t in (p["TSid1"], p["TSid2"]):
            if t not in members[find(t)]:
                members[find(t)].append(t)
    keep = dict(zip(pool["TSid"], pool["dedup_keep"]))
    groups = []
    for gid, (root, ts) in enumerate(members.items()):
        gp = [p for p in out_pairs if find(p["TSid1"]) == root]
        groups.append(dict(groupId=gid, records=ts, pairs=gp,
                           needsReview=any(p["review"] for p in gp),
                           removed=[t for t in ts if not keep.get(t, True)]))

    recs = []
    for t, k, r in zip(pool["TSid"], pool["dedup_keep"], pool["dedup_rule"]):
        r = r if isinstance(r, str) and r else None  # kept records carry NaN here
        recs.append(dict(tsid=t, keep=bool(k), rule=r, reason=RULE_TEXT.get(r) if r else None))
    return dict(
        method=dict(recipesCommit=dedup.RECIPES_COMMIT, options=opt,
                    preferUnits=profile["prefer_units"], preferAnnual=profile["prefer_annual"],
                    curatedPool=profile["pool"], curatedInSelection=int(x["pool"]["TSid"].isin(set(curated)).sum()),
                    window=window),
        records=recs, groups=groups, missingValues=x["missing"],
        counts=dict(records=len(recs), removed=int((~pool["dedup_keep"]).sum()),
                    groups=len(groups), review=sum(1 for p in out_pairs if p["review"])))
