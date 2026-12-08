"""Duplicate detection and resolution: a port of presto-recipes pools/R/dedup.R.

The PReSto paper (Sect. 2.1.3, Fig. 2) describes one deduplication for both
the published compilations and custom selections. The compilations are built
by presto-recipes in R; this module is the same algorithm in Python for the
CRE's data-cleaning step. It is kept in step with dedup.R by the parity tests
in tests/parity, which run the R code on fixed inputs and require identical
decisions here. When dedup.R changes, regenerate those fixtures
(tests/parity/run_r.R) and port the change.

Ported from paleopresto/presto-recipes, branch pools, commit RECIPES_COMMIT.

Inputs are plain DataFrames rather than a database connection, so the caller
can build them from an export or from LiPD files:
  pool             one row per record: TSid, datasetId, tableId, variableName,
                   units, proxy, primaryTimeseries, dataSetName, siteName,
                   archiveType, lat, lon, seasonality, n_win, span_win
  points           TSid, year, value (whole records, not windowed)
  compilations     TSid, compilation (memberships with inThisCompilation)
  publications     datasetId, year, doi, title
  interpretations  TSid, scope, variable, direction, seasonality
  prior            TSid1, TSid2, keep1, keep2, decision_type, source, in the
                   order decisions apply (first match wins)

Missing values are None or NaN. R prints a missing string as "NA" when it
pastes keys and text together; _s() does the same so keys and pattern matches
agree with R.
"""

import math
import re
from itertools import combinations

import numpy as np
import pandas as pd

RECIPES_COMMIT = "3b84ee77ebfda1298adc35f5f5fc7d9629693f21"

DEFAULTS = {
    "max_km": 8, "min_overlap": 10, "r": 0.9, "r_alone": 0.98, "rmse": 0.1,
    "annual_max_resolution": 1.5, "subset_frac": 0.9, "complement_frac": 0.5,
    "priority": ["Pages2kTemperature", "iso2k", "CoralHydro2k"],
    "update_pattern": "recollect|re-collect|update",
    "prefer": "compilation", "version_r": 0.8, "version_km": 50, "same_tol": 0.02,
    # Compilations whose membership the dedup does not read: test tags, and
    # PReSto's own, which these pools compute (a published PReSto compilation
    # would otherwise make its members look curator-separated).
    "ignore_compilations": "test|^PReSto", "cross_same_frac": 0.8,
}

PAIR_COLUMNS = ["TSid1", "TSid2", "km", "cross", "n", "r", "r_diff", "rmse", "rmse_diff",
                "identical", "overlap_frac", "frac1", "frac2", "same_frac", "duplicate", "tier",
                "same_doi", "shared_compilation", "rule", "keep1", "keep2", "pair_rule", "group", "review"]


def _na(x):
    if x is None or x is pd.NA:
        return True
    return isinstance(x, float) and math.isnan(x)


def _true(x):
    # R's x %in% TRUE
    return not _na(x) and x is not False and x == True  # noqa: E712


def _s(x):
    return "NA" if _na(x) else str(x)


def haversine_km(lat1, lon1, lat2, lon2):
    r = math.pi / 180
    lat1, lon1, lat2, lon2 = (np.asarray(v, dtype=float) for v in (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) * r / 2) ** 2 + np.cos(lat1 * r) * np.cos(lat2 * r) * np.sin((lon2 - lon1) * r / 2) ** 2
    return 2 * 6371 * np.arcsin(np.minimum(1, np.sqrt(a)))


def _norm_proxy1(proxy, variable_name):
    p = variable_name if _na(proxy) or proxy == "" else proxy
    return None if _na(p) else re.sub(r"[^a-z0-9]", "", str(p).lower())


def norm_proxy(pool):
    return [_norm_proxy1(p, v) for p, v in zip(pool["proxy"], pool["variableName"])]


def _keys(pool):
    return [f"{_s(a)}|{_s(p)}" for a, p in zip(pool["archiveType"], norm_proxy(pool))]


# Candidate pairs: same archive, same proxy, within max_km, different TSids.
# TSid1 is the record that comes first in the pool, as utils::combn orders them.
def dedup_candidates(pool, opt):
    keys = _keys(pool)
    groups = {}
    for i, k in enumerate(keys):
        groups.setdefault(k, []).append(i)
    lat, lon, ts = pool["lat"].to_numpy(float), pool["lon"].to_numpy(float), pool["TSid"].tolist()
    out = []
    for rows in groups.values():
        if len(rows) < 2:
            continue
        ij = np.array(list(combinations(rows, 2)))
        d = haversine_km(lat[ij[:, 0]], lon[ij[:, 0]], lat[ij[:, 1]], lon[ij[:, 1]])
        for (i, j), dk in zip(ij, d):
            if not math.isnan(dk) and dk <= opt["max_km"]:
                out.append((ts[i], ts[j], float(dk)))
    return out


# Candidate pairs whose archive or proxy labels differ, within max_km.
# TSid1 is the more southerly record, as R's order(pool$lat) leaves it.
def dedup_cross_candidates(pool, opt):
    keys = _keys(pool)
    lat, lon, ts = pool["lat"].to_numpy(float), pool["lon"].to_numpy(float), pool["TSid"].tolist()
    o = sorted(range(len(lat)), key=lambda i: (math.isnan(lat[i]), 0 if math.isnan(lat[i]) else lat[i]))
    dlat = opt["max_km"] / 111
    out = []
    for a in range(len(o) - 1):
        i = o[a]
        if math.isnan(lat[i]):
            continue
        for b in range(a + 1, len(o)):
            j = o[b]
            if math.isnan(lat[j]) or lat[j] - lat[i] > dlat:
                continue
            d = float(haversine_km(lat[i], lon[i], lat[j], lon[j]))
            if not math.isnan(d) and d <= opt["max_km"] and keys[j] != keys[i]:
                out.append((ts[i], ts[j], d))
    return out


def _sd(v):
    return float(np.std(v, ddof=1)) if len(v) > 1 else float("nan")


def _zs(v):
    s = _sd(v)
    if not math.isfinite(s) or s == 0:
        return v * np.nan
    return (v - v.mean()) / s


def _safe_cor(a, b):
    if len(a) < 3 or _sd(a) == 0 or _sd(b) == 0:
        return float("nan")
    a = a - a.mean()
    b = b - b.mean()
    return float(np.sum(a * b) / math.sqrt(np.sum(a * a) * np.sum(b * b)))


def _median_diff(y):
    d = np.diff(y)
    return float(np.median(d)) if len(d) else float("nan")


def _r_seq(lo, hi, by):
    # seq(lo, hi, by = by) as R's seq.default computes it.
    dd = abs(hi - lo) / max(abs(hi), abs(lo)) if max(abs(hi), abs(lo)) > 0 else 0
    if dd < 100 * np.finfo(float).eps:
        return np.array([lo])
    n = int((hi - lo) / by + 1e-10)
    return np.minimum(lo + np.arange(n + 1) * by, hi)


def _r_approx(x, y, xout):
    # stats::approx(x, y, xout): linear, NA outside the range, NA pairs removed.
    ok = ~(np.isnan(x) | np.isnan(y))
    x, y = x[ok], y[ok]
    out = np.full(len(xout), np.nan)
    if len(x) < 2:
        return out
    inside = (xout >= x[0]) & (xout <= x[-1])
    v = xout[inside]
    i = np.clip(np.searchsorted(x, v, side="right") - 1, 0, len(x) - 2)
    j = i + 1
    res = y[i] + (y[j] - y[i]) * ((v - x[i]) / (x[j] - x[i]))
    res = np.where(v == x[j], y[j], res)
    res = np.where(v == x[i], y[i], res)
    out[inside] = res
    return out


def _prep(s):
    s = s.sort_values("year", kind="mergesort")
    s = s[~s["year"].duplicated()]
    return s["year"].to_numpy(float), s["value"].to_numpy(float)


# Similarity of two series given as DataFrames with year and value.
def pair_similarity(s1, s2, same_units, opt):
    y1, v1 = _prep(s1)
    y2, v2 = _prep(s2)
    nan = float("nan")
    if not len(y1) or not len(y2):
        return dict(n=0, r=nan, r_diff=nan, rmse=nan, rmse_diff=nan, identical=False,
                    overlap_frac=0.0, frac1=nan, frac2=nan, same_frac=nan)
    res1, res2 = _median_diff(y1), _median_diff(y2)
    lo, hi = max(y1[0], y2[0]), min(y1[-1], y2[-1])
    span1, span2 = y1[-1] - y1[0], y2[-1] - y2[0]
    overlap_frac = (hi - lo) / max(1e-9, min(span1, span2)) if hi > lo else 0.0
    out = dict(n=0, r=nan, r_diff=nan, rmse=nan, rmse_diff=nan, identical=False,
               overlap_frac=float(overlap_frac), frac1=nan, frac2=nan, same_frac=nan)
    if hi <= lo:
        return out
    amr = opt["annual_max_resolution"]
    if res1 <= amr and res2 <= amr:
        # intersect() of the rounded years, and match() to the first of each.
        r1, r2 = np.round(y1), np.round(y2)
        u1, first1 = np.unique(r1, return_index=True)
        u2, first2 = np.unique(r2, return_index=True)
        _, k1, k2 = np.intersect1d(u1, u2, assume_unique=True, return_indices=True)
        o = np.argsort(first1[k1], kind="stable")
        a, b = v1[first1[k1][o]], v2[first2[k2][o]]
    else:
        grid = _r_seq(lo, hi, max(res1, res2))
        a, b = _r_approx(y1, v1, grid), _r_approx(y2, v2, grid)
    ok = np.isfinite(a) & np.isfinite(b)
    a, b = a[ok], b[ok]
    n = len(a)
    out["n"] = n
    if n <= opt["min_overlap"]:
        return out
    out["r"] = _safe_cor(a, b)
    da, db = np.diff(a), np.diff(b)
    out["r_diff"] = _safe_cor(da, db)
    out["rmse"] = float(np.sqrt(np.mean((a - b) ** 2))) if same_units else nan
    out["rmse_diff"] = float(np.sqrt(np.mean((_zs(da) - _zs(db)) ** 2)))
    out["identical"] = bool(same_units and n == min(len(y1), len(y2)) and np.max(np.abs(a - b)) < 1e-6)
    out["same_frac"] = float(np.mean(np.abs(a - b) < 1e-6))
    # How much of each record lies inside the other's span.
    out["frac1"] = float((hi - lo) / max(1e-9, span1))
    out["frac2"] = float((hi - lo) / max(1e-9, span2))
    return out


def _gt(a, b):
    return not _na(a) and a > b


def _lt(a, b):
    return not _na(a) and a < b


def is_duplicate(m, opt):
    if m["n"] <= opt["min_overlap"]:
        return False
    if m["identical"] or _gt(m["r"], opt["r_alone"]):
        return True
    corr = _gt(m["r"], opt["r"]) or _gt(m["r_diff"], opt["r"])
    close = _lt(m["rmse"], opt["rmse"]) or _lt(m["rmse_diff"], opt["rmse"])
    return corr and close


# Preference score for keeping a record: higher wins.
def preference(pool, membership, pubyear, opt, meta=None, curated=()):
    comps = {}
    for t, c in zip(membership["TSid"], membership["compilation"]):
        comps.setdefault(t, []).append(c)
    pri = opt["priority"]
    rows = {}
    for rec in pool.itertuples(index=False):
        hits = [pri.index(c) + 1 for c in comps.get(rec.TSid, []) if c in pri]
        m = (meta or {}).get(rec.TSid)
        rows[rec.TSid] = dict(priority=len(pri) + 1 - min(hits) if hits else 0,
                              pubyear=pubyear.get(rec.datasetId, float("nan")),
                              n=rec.n_win, span=rec.span_win,
                              meta=0 if _na(m) else m, curated=int(rec.TSid in curated))
    return rows


# 1 or 2: which of two records to keep. Span and n within same_tol of each
# other count as equal. prefer = "compilation" keeps the compilation's own
# record first; compilation priority is only the last tiebreaker in both modes.
def prefer(p1, p2, opt):
    keys = (["span", "n", "pubyear", "meta", "curated", "priority"] if opt["prefer"] == "data"
            else ["curated", "span", "n", "pubyear", "priority"])
    for k in keys:
        a, b = p1[k], p2[k]
        if _na(a) and not _na(b):
            return 2
        if not _na(a) and _na(b):
            return 1
        if _na(a) or _na(b) or a == b:
            continue
        if k in ("span", "n") and abs(a - b) <= opt["same_tol"] * max(abs(a), abs(b)):
            continue
        return 1 if a > b else 2
    return 1


_ANNUAL = {"annual", "ann", "tann", "1", "meanannual", "yearly"}


def norm_season(x):
    if _na(x):
        return None
    s = re.sub(r"[^A-Za-z0-9]", "", str(x)).lower()
    if s in ("", "na"):
        return None
    return "annual" if s in _ANNUAL else s


def _dataset_keys(pool, season):
    has_proxy = [not _na(p) and p != "" for p in pool["proxy"]]
    np_ = norm_proxy(pool)
    out = []
    for hp, ds, pk, t, se in zip(has_proxy, pool["datasetId"], np_, pool["TSid"], pool["seasonality"]):
        k = f"{_s(ds)}|{_s(pk) if hp else 'tsid:' + _s(t)}"
        out.append(f"{k}|{_s(norm_season(se))}" if season else k)
    return out


def _desc(v):
    # Sort key for "largest first, missing last".
    return (1, 0) if _na(v) else (0, -v)


# Stage 0: one record per dataset, proxy and season. Returns the TSids dropped.
# Only columns that name their proxy are collapsed: with no proxy, two
# temperature columns of one core (alkenone and Mg/Ca SST) cannot be told
# apart from two versions of one record, and both are kept.
def collapse_within_dataset(pool, prefer_units=(), curated=()):
    key = _dataset_keys(pool, season=True)
    recs = list(pool.itertuples(index=False))
    o = sorted(range(len(recs)), key=lambda i: (
        key[i], -int(recs[i].TSid in curated), -int(_true(recs[i].primaryTimeseries)),
        -int(recs[i].units in prefer_units), _desc(recs[i].n_win), _s(recs[i].tableId), recs[i].TSid))
    seen, drop = set(), []
    for i in o:
        # Curated records are never collapsed away: a compilation that kept two
        # records from one core kept them deliberately.
        if key[i] in seen and recs[i].TSid not in curated:
            drop.append(recs[i].TSid)
        seen.add(key[i])
    return drop


_ANNUAL_TYPE = re.compile(r"^annual|^ann\+|\+ann$|notspecified|warmest.*coldest|coldest.*warmest|summer.*winter|winter.*summer")


# Annual-type seasonality: annual, unspecified (read as annual, as Erb et al.
# 2022 do), or the mean of the warmest and coldest months.
def annual_type(x):
    if _na(x):
        return True
    s = re.sub(r"[^A-Za-z0-9+]", "", str(x)).lower()
    return not s or norm_season(x) == "annual" or bool(_ANNUAL_TYPE.search(s))


# Stage 0d: within one dataset and proxy, an annual-type record stands for the
# site; seasonal records are kept only where there is none (then every season
# stays). Returns the TSids dropped.
def prefer_annual_records(pool):
    key = _dataset_keys(pool, season=False)
    ann = [annual_type(x) for x in pool["seasonality"]]
    ann_keys = {k for k, a in zip(key, ann) if a}
    return [t for t, k, a in zip(pool["TSid"], key, ann) if not a and k in ann_keys]


# Stage 0b: one record per site for large uniform syntheses (see the config's
# one_record_per_site). Returns the TSids dropped.
def collapse_syntheses(publications, pool, rules):
    if not rules:
        return []
    pubs = publications[publications["title"].notna()][["datasetId", "title"]].drop_duplicates()
    drop = []
    for r in rules:
        pat = re.compile(r["publication_title"])
        ds = set(pubs["datasetId"][[bool(pat.search(t)) for t in pubs["title"]]])
        hit = pool["datasetId"].isin(ds) & ~pool["TSid"].isin(drop)
        if not hit.any():
            continue
        s = pool[hit]
        if r.get("primary_only"):
            prim = s["primaryTimeseries"].map(_true).astype(bool)
            has_primary = s["datasetId"].isin(set(s["datasetId"][prim]))
            off = has_primary & ~prim
            drop += s["TSid"][off].tolist()
            s = s[~off]
        ps = r.get("prefer_season")
        ps = set(ps if isinstance(ps, (list, tuple)) else [ps])
        recs = list(s.itertuples(index=False))
        recs.sort(key=lambda x: (x.datasetId, -int(norm_season(x.seasonality) in ps), _desc(x.n_win), x.TSid))
        first, seen = [], set()
        for x in recs:
            if x.datasetId in seen:
                drop.append(x.TSid)
            else:
                seen.add(x.datasetId)
                first.append(x)
        others = pool[~pool["datasetId"].isin(ds) & ~pool["TSid"].isin(drop)]
        okeys = norm_proxy(others)
        for x in first:
            xk = _norm_proxy1(x.proxy, x.variableName)
            sel = [k is not None and k == xk and a == x.archiveType
                   for k, a in zip(okeys, others["archiveType"])]
            o2 = others[sel]
            if len(o2):
                d = haversine_km(x.lat, x.lon, o2["lat"], o2["lon"])
                if np.any(d[~np.isnan(d)] <= r["defer_within_km"]):
                    drop.append(x.TSid)
    return drop


# Stage 0c: one record per site for a proxy, preferring a compilation's copy
# (see the config's same_site). Returns the TSids dropped.
def site_stem(name):
    if _na(name):
        return None
    x = re.sub(r"\..*$", "", str(name), flags=re.S).lower()
    return re.sub(r"lake|pond|lac|lago|laguna|[^a-z]", "", x)


def collapse_same_site(compilations, pool, rules):
    if not rules:
        return []
    drop = []
    for r in rules:
        rp = _norm_proxy1(r["proxy"], r["proxy"])
        pr = pd.Series([k is not None and k == rp for k in norm_proxy(pool)], index=pool.index)
        members = set(compilations["TSid"][compilations["compilation"].str.lower() == r["prefer_compilation"].lower()])
        pref = pool["TSid"].isin(members)
        keep = pool[pr & pref]
        other = pool[pr & ~pref & ~pool["TSid"].isin(drop)]
        if not len(keep):
            continue
        bs = [site_stem(n) for n in keep["dataSetName"]]
        for x in other.itertuples(index=False):
            km = haversine_km(x.lat, x.lon, keep["lat"], keep["lon"])
            a = site_stem(x.dataSetName)
            named = np.array([a is not None and b is not None and len(a) >= 4 and len(b) >= 4
                              and (a.startswith(b) or b.startswith(a)) for b in bs])
            hit = (km <= r["within_km"]) | ((km <= r["named_within_km"]) & named)
            if np.any(hit[~np.isnan(km)]):
                drop.append(x.TSid)
    return drop


def _meta_scores(interpretations, tsids):
    im = interpretations[interpretations["TSid"].isin(tsids)]
    out = {}
    for t, sc, var, dr, se in zip(im["TSid"], im["scope"], im["variable"], im["direction"], im["seasonality"]):
        if _na(sc) or str(sc).lower() not in ("climate", "isotope"):
            continue
        out.setdefault(t, None)
        # SQL: a row with no direction makes the row's sum NULL, which sum() skips.
        if _na(dr):
            continue
        v = int(not _na(var)) + int(str(dr).lower() in ("positive", "negative", "increase", "decrease")) \
            + int(not _na(se) and se != "")
        out[t] = v if out[t] is None else out[t] + v
    return out


def _doi_sets(publications):
    p = publications[publications["doi"].notna()]
    out = {}
    for ds, d in zip(p["datasetId"], p["doi"]):
        d = str(d).strip(" ").lower()
        if not d:
            continue
        out.setdefault(ds, set()).add(re.sub(r"^https?://(dx\.)?doi\.org/", "", d))
    return out


def _empty_frame(cols, n=0):
    return pd.DataFrame({c: [None] * n for c in cols})


# Resolve duplicates in a selected pool. Returns (pairs, pool) where pool has
# dedup_keep and dedup_rule columns and pairs records every decision and its rule.
def dedup_pool(pool, points, compilations, publications, interpretations, prior=None,
               prefer_units=(), syntheses=(), curated=(), opt=None, same_site=(), prefer_annual=False):
    opt = {**DEFAULTS, **(opt or {})}
    curated = set(curated)
    pool = pool.reset_index(drop=True)
    membership = compilations[["TSid", "compilation"]]

    within = collapse_within_dataset(pool, prefer_units, curated)
    within += collapse_syntheses(publications, pool[~pool["TSid"].isin(within)], syntheses)
    site = [t for t in collapse_same_site(membership, pool[~pool["TSid"].isin(within)], same_site)
            if t not in curated]
    # Seasonal siblings of an annual record go even when curated: a compilation
    # keeps them for seasonal composites, not as separate sites.
    seas = prefer_annual_records(pool[~pool["TSid"].isin(within + site)]) if prefer_annual else []
    w_set, site_set, seas_set = set(within), set(site), set(seas)

    def rule0(t):
        if t in w_set:
            return "within-dataset"
        if t in site_set:
            return "same-site"
        if t in seas_set:
            return "annual-preferred"
        return None

    stage0 = w_set | site_set | seas_set
    all_pool = pool.copy()
    pool = pool[~pool["TSid"].isin(stage0)].reset_index(drop=True)
    data_mode = opt["prefer"] == "data"
    near = {**opt, "max_km": max(opt["max_km"], opt["version_km"])} if data_mode else opt
    cand = [(a, b, d, False) for a, b, d in dedup_candidates(pool, near)]
    cand += [(a, b, d, True) for a, b, d in dedup_cross_candidates(pool, opt)]
    # Different seasons of one dataset are not duplicates of each other, however
    # well they correlate: that is a choice an algorithm makes, not a pool.
    idx = {t: i for i, t in enumerate(pool["TSid"])}
    ds = pool["datasetId"].tolist()
    cand = [c for c in cand if ds[idx[c[0]]] != ds[idx[c[1]]]]

    if not cand:
        all_pool["dedup_keep"] = ~all_pool["TSid"].isin(stage0)
        all_pool["dedup_rule"] = [rule0(t) for t in all_pool["TSid"]]
        return _empty_frame(PAIR_COLUMNS), all_pool

    ser = {t: g[["year", "value"]] for t, g in points.groupby("TSid", sort=False)}
    empty = pd.DataFrame({"year": [], "value": []})
    units = pool["units"].tolist()
    rows = []
    for a, b, d, cross in cand:
        ua, ub = units[idx[a]], units[idx[b]]
        su = not _na(ua) and not _na(ub) and ua == ub
        m = pair_similarity(ser.get(a, empty), ser.get(b, empty), su, opt)
        dup = is_duplicate(m, opt) and d <= opt["max_km"]
        if cross:
            dup = m["n"] > opt["min_overlap"] and _gt(m["same_frac"], opt["cross_same_frac"] - 1e-300) \
                and m["same_frac"] >= opt["cross_same_frac"]
        rows.append(dict(TSid1=a, TSid2=b, km=d, cross=cross, **m, duplicate=dup,
                         tier="strict" if dup else None, same_doi=None, shared_compilation=None))

    pubs = publications[["datasetId", "year"]]
    pubs = pubs[pubs["year"].notna()]
    pubyear = pubs.groupby("datasetId")["year"].max().to_dict()
    meta = None
    if data_mode:
        # Interpretation metadata: one point each for a named variable, a
        # direction and a season, summed over climate- and isotope-scope entries.
        meta = _meta_scores(interpretations, set(pool["TSid"]))
        dois = _doi_sets(publications)
        ign = re.compile(opt["ignore_compilations"], re.I)
        mem = {}
        for t, c in zip(membership["TSid"], membership["compilation"]):
            if not ign.search(str(c)):
                mem.setdefault(t, set()).add(c)
        for p in rows:
            p["same_doi"] = bool(dois.get(ds[idx[p["TSid1"]]], set()) & dois.get(ds[idx[p["TSid2"]]], set()))
            p["shared_compilation"] = bool(mem.get(p["TSid1"], set()) & mem.get(p["TSid2"], set()))
            if (not p["duplicate"] and not p["cross"] and p["n"] > opt["min_overlap"]
                    and not p["shared_compilation"]
                    and (_gt(p["r"], opt["version_r"]) or _gt(p["r_diff"], opt["version_r"]))):
                p["tier"] = "version"
    pref = preference(pool, membership, pubyear, opt, meta, curated)
    text = {t: f"{_s(a)} {_s(b)} {_s(c)}" for t, a, b, c in
            zip(pool["TSid"], pool["dataSetName"], pool["siteName"], pool["variableName"])}
    n_win = dict(zip(pool["TSid"], pool["n_win"]))
    upd = re.compile(opt["update_pattern"], re.I)

    # A PReSto curator's decision (dedup_decisions.csv) on a candidate pair
    # applies even when the pair falls short of every duplicate tier. Other
    # logs (DoD2k) still apply only to pairs that reach a tier.
    prior_rows = [] if prior is None else list(prior.itertuples(index=False))
    own = {frozenset((p.TSid1, p.TSid2)) for p in prior_rows if re.match("presto", str(p.source), re.I)}
    for p in rows:
        if p["tier"] is None and frozenset((p["TSid1"], p["TSid2"])) in own:
            p["tier"] = "prior"

    for p in rows:
        p["rule"] = p["keep1"] = p["keep2"] = None
        if p["tier"] is None:
            continue
        a, b = p["TSid1"], p["TSid2"]
        pk = next((q for q in prior_rows if (q.TSid1 == a and q.TSid2 == b) or (q.TSid1 == b and q.TSid2 == a)), None)
        if pk is not None:
            d1, d2 = (pk.keep1, pk.keep2) if pk.TSid1 == a else (pk.keep2, pk.keep1)
            p.update(rule="prior", keep1=_bool(d1), keep2=_bool(d2))
            continue
        if p["tier"] == "version":
            # Same publication and close, or the same values (r > r_alone) with
            # coordinates that differ between compilations.
            if (p["same_doi"] and p["km"] <= opt["max_km"]) or _gt(p["r"], opt["r_alone"]):
                w = prefer(pref[a], pref[b], opt)
                p.update(rule="version", keep1=w == 1, keep2=w == 2)
            else:
                p.update(rule="review", keep1=True, keep2=True)
            continue
        up1, up2 = bool(upd.search(text[a])), bool(upd.search(text[b]))
        w = prefer(pref[a], pref[b], opt)
        fr = [f for f in (p["frac1"], p["frac2"]) if not _na(f)]
        f_short = max(fr) if fr else -math.inf
        longer = 1 if n_win[a] >= n_win[b] else 2
        c1, c2 = a in curated, b in curated
        if p["identical"]:
            rule = "identical"
            if c1 != c2 and not data_mode:
                w = 1 if c1 else 2
        elif c1 != c2 and not data_mode:
            # One copy is the compilation's own record: keep the curated one.
            rule, w = "curated", (1 if c1 else 2)
        elif up1 != up2:
            rule, w = "update", (1 if up1 else 2)
        elif f_short >= opt["subset_frac"]:
            rule, w = "subset", (prefer(pref[a], pref[b], opt) if data_mode else longer)
        elif p["overlap_frac"] < opt["complement_frac"]:
            p.update(rule="complementary", keep1=True, keep2=True)
            continue
        else:
            rule, w = "partial", longer
        p.update(rule=rule, keep1=w == 1, keep2=w == 2)

    for p in rows:
        p["duplicate"] = p["tier"] is not None
    res_drop, both = resolve_groups(rows, pref, opt, own)
    drop = set(res_drop) | set(both)
    all_pool["dedup_keep"] = ~all_pool["TSid"].isin(stage0 | drop)
    all_pool["dedup_rule"] = [rule0(t) if t in stage0 else ("cross-dataset" if t in drop else None)
                              for t in all_pool["TSid"]]
    for p in rows:
        p["review"] = p["rule"] in ("partial", "review")
    # No two kept records may be a decided duplicate pair.
    kept = set(all_pool["TSid"][all_pool["dedup_keep"]])
    bad = [p for p in rows if p["duplicate"] and not (p["keep1"] is True and p["keep2"] is True)
           and not p["review"] and p["TSid1"] in kept and p["TSid2"] in kept]
    if bad:
        raise ValueError(f"dedup kept both records of {len(bad)} duplicate pair(s): "
                         + "; ".join(f"{p['TSid1']} ~ {p['TSid2']}" for p in bad))
    return pd.DataFrame(rows, columns=PAIR_COLUMNS), all_pool


def _unique(xs):
    return list(dict.fromkeys(xs))


# Which records each group of linked duplicates keeps. The decided pairs (one
# copy kept, one dropped) form a "beats" graph. Within a connected group,
# records are taken in order and each is kept unless it is a decided
# duplicate of a record already kept, so a record is dropped only while some
# copy that beat it survives: in a chain (A loses to B, B to C) without A~C,
# A is kept, since B is dropped and A's measurements would otherwise go
# unrepresented.
#   - Where the group's decisions are consistent (no cycle), the order follows
#     them, winners before losers (ties by preference), so every pairwise
#     decision stands.
#   - Where they conflict (three copies of one record, each losing one
#     pairwise decision), no order honours them all. A PReSto review decides
#     first (its winners lead, its losers trail), then the pool's preference;
#     DoD2k decisions inside the cycle are set aside. The group's pairs are
#     marked rule "group", with the pairwise rule kept in pair_rule.
# Updates rows in place. Returns (dropped TSids, TSids of pairs that drop both).
def resolve_groups(rows, pref, opt, own_key=frozenset()):
    for p in rows:
        p["pair_rule"], p["group"] = p["rule"], None
    dec = [k for k, p in enumerate(rows) if p["duplicate"] and (p["keep1"] is True) != (p["keep2"] is True)]
    both = _unique(t for p in rows if p["duplicate"] and p["keep1"] is False and p["keep2"] is False
                   for t in (p["TSid1"], p["TSid2"]))
    if not dec:
        return [], both
    edges = []
    for k in dec:
        p = rows[k]
        w, l = (p["TSid1"], p["TSid2"]) if p["keep1"] is True else (p["TSid2"], p["TSid1"])
        edges.append((w, l, k, frozenset((w, l)) in own_key))
    nodes = _unique([e[0] for e in edges] + [e[1] for e in edges])
    # Groups are labelled, as in R, by the position (from 1) of their first node.
    comp = {t: i + 1 for i, t in enumerate(nodes)}
    changed = True
    while changed:
        changed = False
        for w, l, _, _ in edges:
            ca, cb = comp[w], comp[l]
            if ca != cb:
                hi, lo = max(ca, cb), min(ca, cb)
                for t in comp:
                    if comp[t] == hi:
                        comp[t] = lo
                changed = True

    def by_pref(ts):  # insertion sort on the pool's preference
        out = []
        for t in ts:
            k = next((i for i, o in enumerate(out) if prefer(pref[t], pref[o], opt) == 1), None)
            if k is None:
                out.append(t)
            else:
                out.insert(k, t)
        return out

    drop = []
    for g in _unique(comp[t] for t in nodes):
        mem = sorted(t for t in nodes if comp[t] == g)
        eg = [e for e in edges if e[0] in mem]
        # Kahn's algorithm: winners before losers; ties by preference.
        order, left = [], list(mem)
        while True:
            beaten = {l for w, l, _, _ in eg if w in left}
            free = [t for t in left if t not in beaten]
            if not free:
                break
            t = by_pref(free)[0]
            order.append(t)
            left.remove(t)
        cyclic = bool(left)
        if cyclic:
            ow = _unique(e[0] for e in eg if e[3])
            ol = _unique(e[1] for e in eg if e[3])
            order = _unique(by_pref([t for t in ow if t not in ol])
                            + by_pref([t for t in mem if t not in ow and t not in ol])
                            + by_pref([t for t in ol if t not in ow]) + by_pref([t for t in ow if t in ol]))
        kept = []
        for t in order:
            nb = [w for w, l, _, _ in eg if l == t] + [l for w, l, _, _ in eg if w == t]
            (drop if any(x in kept for x in nb) else kept).append(t)
        if cyclic:
            for _, _, k, _ in eg:
                p = rows[k]
                p.update(rule="group", group=g, keep1=p["TSid1"] in kept, keep2=p["TSid2"] in kept)
    return drop, both


def _bool(v):
    if _na(v):
        return None
    if isinstance(v, str):
        return {"TRUE": True, "FALSE": False}.get(v.upper())
    return bool(v)
