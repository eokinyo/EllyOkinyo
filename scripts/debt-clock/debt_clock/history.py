"""History files for the debt clock sparklines (team-ops #143, Stage B).

Writes samples/history/{slug}.json, one per country, from the same official
sources as the country files, with full-history requests:

  public debt, % of GDP, deficit, net interest   IMF WEO (GGXWDG, GGXWDG_NGDP, GGXCNL, GGXONLB)
  private debt                                   BIS WS_TC 2.0, private non-financial (P), national currency
  private debt, Kenya                            IMF Global Debt Database: ratio x GDP (BIS has no Kenya series)
  per person, old-age dependency                 UN WPP 2024 (1 July population; 5-year age groups)
  pension spending                               Eurostat gov_10a_exp GF1002 (EU, Norway) or OECD SOCX old age (UK, US, Japan)
  pension contributions, Finland                 ETK total premium income

Rules (Elly, 15 Dec 2026): one source per series, no mixed back-fills; nothing
is filled or interpolated; a missing period is null. Every series names its
source, request URL and retrieval time. The last official point of every series
must equal the country file's figure, or the run fails and nothing is written.
"""
import csv
import io
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from .countries import COUNTRIES, EUROSTAT_GEO
from .http import get, post_json, response_outage
from . import sources as S

SCHEMA_VERSION = "1.2.0"
ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"
OUT = SAMPLES / "history"
SDMX_CSV = {"Accept": "application/vnd.sdmx.data+csv;version=1.0.0"}
WPP_START, WPP_LAST_ESTIMATE = 1950, 2023  # WPP 2024: estimates to 2023, projections from 2024 (as the v1 status flags)


class HistoryError(RuntimeError):
    pass


class HistoryOutage(HistoryError):
    def __init__(self, message, response, url):
        super().__init__(message)
        self.debt_outage = response_outage(response, url, f"HistoryError: {message}")


def need(cond, msg):
    if not cond:
        raise HistoryError(msg)


def fetch_text(url, headers=None, tries=4):
    """GET with an extra retry on an empty 200 body (the IMF API sometimes returns one)."""
    for i in range(tries):
        r = get(url, headers=headers)
        if r.status_code == 200 and r.text.strip():
            return r.text
        time.sleep(3 * (i + 1))
    error = f"{url} returned HTTP {r.status_code} with {len(r.text)} bytes after {tries} tries"
    if 500 <= r.status_code < 600:
        raise HistoryOutage(error, r, url)
    raise HistoryError(error)


# ------------------------------------------------------------------ fetchers
def fetch_weo():
    url = S.weo_url(("GGXWDG", "GGXWDG_NGDP", "GGXCNL", "GGXONLB"), start=1980, end=2026)
    return url, S.parse_weo_csv(fetch_text(url, SDMX_CSV))


def fetch_bis():
    codes = "+".join(c[1] for c in COUNTRIES if c[0] != "KEN")
    url = f"{S.BIS_BASE}Q.{codes}.P.A.M.XDC.A?format=csv"
    out = {}
    for row in S.bis_rows(fetch_text(url), url):
        v = S._num(row["OBS_VALUE"])
        rec = out.setdefault(row["BORROWERS_CTY"], {"unit_mult": int(row["UNIT_MULT"] or 0), "values": {}})
        if v is not None:
            rec["values"][row["TIME_PERIOD"]] = v
    return url, out


def fetch_gdd_kenya():
    url = f"{S.GDD_BASE}KEN.F3T4_PS_POGDP_PT+B1GQ_V_XDC.A"
    return url, S.parse_gdd_csv(fetch_text(url, SDMX_CSV))


def parse_eurostat_all(body):
    """JSON-stat 2.0 -> {geo: {year: value}} for every non-null cell (single-valued other dimensions)."""
    ids, size, dims, vals = body["id"], body["size"], body["dimension"], body.get("value", {})
    strides, acc = {}, 1
    for name, n in reversed(list(zip(ids, size))):
        strides[name] = acc
        acc *= n
    out = {}
    for geo, g in dims["geo"]["category"]["index"].items():
        for t, ti in dims["time"]["category"]["index"].items():
            v = vals.get(str(g * strides["geo"] + ti * strides["time"]))
            if v is not None:
                out.setdefault(geo, {})[int(t)] = v
    return out


def fetch_eurostat(geos):
    url = (f"{S.ESTAT_EXP}?format=JSON&lang=en&" + "&".join(f"geo={g}" for g in geos) +
           "&sector=S13&cofog99=GF1002&na_item=TE&unit=PC_GDP")
    return url, parse_eurostat_all(json.loads(fetch_text(url)))


def fetch_socx(iso3s):
    url = f"{S.OECD_SOCX}{'+'.join(iso3s)}.A.SOCX.PT_B1GQ.ES10._T.TP11._Z?format=csv"
    out = {}
    for row in csv.DictReader(io.StringIO(fetch_text(url))):
        v = S._num(row["OBS_VALUE"])
        if v is not None:
            out.setdefault(row["REF_AREA"], {})[int(row["TIME_PERIOD"])] = v
    return url, out


def fetch_etk():
    body = {"query": [{"code": "Vuosi", "selection": {"filter": "all", "values": ["*"]}},
                      {"code": "Maksutulo", "selection": {"filter": "item", "values": ["508"]}},
                      {"code": "Eläkelaki (Vastuulaitos)", "selection": {"filter": "item", "values": ["825"]}}],
            "response": {"format": "json-stat2"}}
    r = post_json(S.ETK_TABLE, body)
    if 500 <= r.status_code < 600:
        raise HistoryOutage(f"ETK {S.ETK_TABLE} returned HTTP {r.status_code}", r, S.ETK_TABLE)
    need(r.status_code == 200, f"ETK {S.ETK_TABLE} returned HTTP {r.status_code}")
    d = r.json()
    years = list(d["dimension"]["Vuosi"]["category"]["index"])
    return S.ETK_TABLE, {int(y): v for y, v in zip(years, d["value"]) if v is not None}


# ------------------------------------------------------------------ builders
def qindex(p):
    return int(p[:4]) * 4 + int(p[-1]) - 1


def qperiod(i):
    return f"{i // 4}-Q{i % 4 + 1}"


def annual(values, last, first=None, nd=None):
    """Annual dict -> (start, list) from the first non-null year (or `first`) to `last`; gaps stay null."""
    ys = [y for y in values if y <= last and values[y] is not None]
    need(ys, "empty annual series")
    start = first if first is not None else min(ys)
    seq = [values.get(y) for y in range(start, last + 1)]
    if nd is not None:
        seq = [None if v is None else round(v, nd) for v in seq]
    return str(start), seq


def series(freq, start, values, unit, mult, last, src, **extra):
    need(values and values[-1] is not None, f"series ending {last} has no last official value")
    s = {"freq": freq, "start": start, "unit": unit, "mult": mult, "values": values,
         "last_official": last, "sources": src}
    s.update({k: v for k, v in extra.items() if v is not None})
    return s


def close(a, b, rel=1e-6, ab=0.01):
    return abs(a - b) <= max(abs(b) * rel, ab)


def t0_of(country, key):
    """(period, value) the card shows for a series key, or None when the card has no t0."""
    V = country["variables"]
    var, _, part = key.partition(".")
    d = V[var]["data"]
    if not d or d.get("value", 0) is None:
        return None
    if var in ("public_debt", "private_debt"):
        p = d[part]["t0"]
    elif var in ("public_debt_pct_gdp", "pension_spending"):
        p = d["series"]["t0"]
    elif var == "old_age_dependency":
        p = d["latest"]
    else:
        return None
    return p["period"], p["value"]


def last_value(s):
    v = s["values"][-1]
    return None if v is None else v * s["mult"]


def build_country(c, iso3, raw, retrieved):
    iso2, name, slug, cur = c[1], c[2], c[3], c[4]
    V = raw["country"][slug]
    pop = raw["wpp"][iso3]["pop_july"]
    oadr = raw["wpp"][iso3]["oadr"]
    src = {}
    out = {}

    def add_src(sid, **kw):
        kw["retrieved_at"] = retrieved[kw.pop("_r")]
        src[sid] = kw

    weo = raw["weo"]
    rec = weo.get((iso3, "GGXWDG"))
    need(rec and rec["latest_actual"], f"{iso3}: WEO GGXWDG missing")
    la = rec["latest_actual"]
    t0p = t0_of(V, "public_debt.total")
    need(t0p and int(t0p[0]) == la, f"{iso3}: WEO latest actual {la} differs from the card's period {t0p and t0p[0]}")
    add_src("weo", name="IMF World Economic Outlook", url=raw["urls"]["weo"], series_code="GGXWDG, GGXWDG_NGDP, GGXCNL, GGXONLB",
            vintage=V["variables"]["public_debt"]["data"]["inputs"][0]["vintage"], _r="weo")
    add_src("wpp", name="UN World Population Prospects 2024", url=S.WPP_DEMOG + " ; " + S.WPP_AGE,
            series_code="TPopulation1July; PopTotal by AgeGrpStart (Variant Medium)", vintage="UN WPP 2024 revision", _r="wpp")
    # OBS_VALUE already comes in national currency units (SCALE only describes the published
    # presentation), so values are stored in billions with mult 1e9 to keep the file small.
    scale = 1e9
    st, vals = annual({y: v / scale for y, v in rec["values"].items()}, la, nd=6)
    out["public_debt.total"] = series("A", st, vals, cur, scale, str(la), ["weo"], code="GGXWDG")
    y0 = int(st)
    pp = [None if v is None else round(v * scale / pop[y0 + i], 2) for i, v in enumerate(vals)]
    out["public_debt.per_person"] = series("A", st, pp, cur + " per person", 1, str(la), ["weo", "wpp"],
                                           formula="GGXWDG / population on 1 July of the same year")
    r2 = weo[(iso3, "GGXWDG_NGDP")]
    st2, v2 = annual(r2["values"], la)
    out["public_debt_pct_gdp"] = series("A", st2, v2, "percent of GDP", 1, str(la), ["weo"], code="GGXWDG_NGDP")
    nl, pb = weo[(iso3, "GGXCNL")], weo[(iso3, "GGXONLB")]
    deficit = {y: -v / scale for y, v in nl["values"].items()}
    st3, v3 = annual(deficit, la, nd=6)
    out["deficit.total"] = series("A", st3, v3, cur, scale, str(la), ["weo"], formula="-GGXCNL (full-year figure)")
    ni = {y: (pb["values"][y] - nl["values"][y]) / scale for y in nl["values"] if y in pb["values"]}
    need(pb["scale"] == nl["scale"], f"{iso3}: GGXONLB and GGXCNL scales differ")
    st4, v4 = annual(ni, la, nd=6)
    out["net_interest.total"] = series("A", st4, v4, cur, scale, str(la), ["weo"], formula="GGXONLB - GGXCNL (full-year figure)")

    if iso3 == "KEN":
        g = raw["gdd"]
        ratio, gdp = g.get(("KEN", "F3T4_PS_POGDP_PT"), {}), g.get(("KEN", "B1GQ_V_XDC"), {})
        need(ratio and gdp, "KEN: GDD private debt ratio or GDP missing")
        lk = int(t0_of(V, "private_debt.total")[0])
        need(max(ratio) == lk, f"KEN: GDD latest ratio year {max(ratio)} differs from the card's {lk}")
        lev = {y: ratio[y] / 100 * gdp[y] / 1e9 for y in ratio if y in gdp}
        st5, v5 = annual(lev, lk, nd=6)
        ppk = [None if v is None else round(v * 1e9 / pop[int(st5) + i], 2) for i, v in enumerate(v5)]
        add_src("gdd", name="IMF Global Debt Database", url=raw["urls"]["gdd"], series_code="F3T4_PS_POGDP_PT, B1GQ_V_XDC",
                vintage="IMF Global Debt Database (IMF.FAD,GDD)", _r="gdd")
        warn = ("Substitute source: the BIS has no Kenya series, so this is the IMF Global Debt Database private debt ratio "
                "times GDP, annual, total private sector only. Not comparable with the BIS series used for other countries.")
        out["private_debt.total"] = series("A", st5, v5, cur, 1e9, str(lk), ["gdd"], formula="F3T4_PS_POGDP_PT / 100 x B1GQ_V_XDC", warning=warn)
        out["private_debt.per_person"] = series("A", st5, ppk, cur + " per person", 1, str(lk), ["gdd", "wpp"],
                                                formula="private debt / population on 1 July of the same year", warning=warn)
    else:
        b = raw["bis"].get(iso2)
        need(b and b["values"], f"{iso3}: BIS WS_TC P series missing")
        lq = t0_of(V, "private_debt.total")[0]
        need(max(b["values"], key=qindex) == lq, f"{iso3}: BIS latest quarter {max(b['values'], key=qindex)} differs from the card's {lq}")
        q0, q1 = min(qindex(p) for p in b["values"]), qindex(lq)
        qv = [b["values"].get(qperiod(i)) for i in range(q0, q1 + 1)]
        mult = 10 ** b["unit_mult"]
        add_src("bis", name="BIS total credit statistics", url=raw["urls"]["bis"], series_code=f"WS_TC Q.{iso2}.P.A.M.XDC.A",
                vintage="BIS WS_TC 2.0", _r="bis")
        out["private_debt.total"] = series("Q", qperiod(q0), qv, cur, mult, lq, ["bis"], code=f"Q.{iso2}.P.A.M.XDC.A")
        p0 = max(q0, WPP_START * 4)  # population starts in 1950, so per person starts there too
        ppq = [None if v is None else round(v * mult / pop[(p0 + i) // 4], 2) for i, v in enumerate(qv[p0 - q0:])]
        out["private_debt.per_person"] = series("Q", qperiod(p0), ppq, cur + " per person", 1, lq, ["bis", "wpp"],
                                                formula="private debt / population on 1 July of the same year")

    ps = V["variables"]["pension_spending"]["data"]
    if ps and ps.get("value", 0) is not None:
        lp = int(ps["series"]["t0"]["period"])
        surl = ps["inputs"][0]["source_url"]
        if "eurostat" in surl:
            geo = EUROSTAT_GEO.get(iso3, iso2)
            d = raw["estat"].get(geo, {})
            add_src("estat", name="Eurostat, government expenditure by function (gov_10a_exp)", url=raw["urls"]["estat"],
                    series_code=f"gov_10a_exp {geo} S13 GF1002 TE PC_GDP", vintage="Eurostat gov_10a_exp", _r="estat")
            sid = "estat"
        else:
            d = raw["socx"].get(iso3, {})
            add_src("socx", name="OECD Social Expenditure database (SOCX), old age", url=raw["urls"]["socx"],
                    series_code=f"SOCX {iso3} PT_B1GQ ES10 TP11", vintage="OECD SOCX", _r="socx")
            sid = "socx"
        need(d and max(d) == lp, f"{iso3}: pension spending latest year {d and max(d)} differs from the card's {lp}")
        st6, v6 = annual(d, lp)
        out["pension_spending"] = series("A", st6, v6, "percent of GDP", 1, str(lp), [sid])

    if iso3 == "FIN":
        e = raw["etk"]
        pc = V["variables"]["pension_contributions"]["data"]
        le = int(pc["inputs"][0]["period"])
        need(e and le in e, f"FIN: ETK has no {le} premium income")
        need(close(e[le] * 1e6, pc["inputs"][0]["value"]), f"FIN: ETK {le} premium income differs from the card's input")
        add_src("etk", name="Finnish Centre for Pensions (ETK), premium income", url=S.ETK_TABLE,
                series_code="aikas02_maksutulo: Maksutulo 508, Eläkelaki 825", vintage="ETK statistical database", _r="etk")
        st7, v7 = annual(e, le)
        out["pension_contributions.total"] = series("A", st7, v7, cur, 1e6, str(le), ["etk"])

    dep = V["variables"]["old_age_dependency"]["data"]
    ld = int(dep["latest"]["period"])
    st8, v8 = annual(oadr, ld, first=WPP_START, nd=4)
    out["old_age_dependency"] = series("A", st8, v8, "old-age population per 100 aged 15-64", 1, str(WPP_LAST_ESTIMATE), ["wpp"],
                                       projection_from=str(WPP_LAST_ESTIMATE + 1), last_period=str(ld),
                                       formula="100 x population aged 65+ / population aged 15-64 (5-year age groups)")
    return {"schema_version": SCHEMA_VERSION, "kind": "debt_clock_history",
            "country": {"iso3": iso3, "slug": slug, "name": name, "currency": cur},
            "generated_at": retrieved["run"], "sources": src, "series": out}


def check(hist, country):
    """Consistency gate: every series' last point equals the card's figure. Returns a list of errors."""
    errs = []
    for key, s in hist["series"].items():
        if not s["values"] or s["values"][-1] is None:
            errs.append(f"{key}: no last value")
            continue
        t = t0_of(country, key)
        if t is None:
            continue
        last = s.get("last_period", s["last_official"])
        if t[0] != last:
            errs.append(f"{key}: ends {last}, card shows {t[0]}")
        elif not close(last_value(s), t[1], rel=1e-5):
            errs.append(f"{key}: last value {last_value(s)} differs from the card's {t[1]}")
    return errs


def main(argv=None):
    retrieved = {"run": S.now_utc()}
    raw = {"urls": {}, "country": {c[3]: json.loads((SAMPLES / f"{c[3]}.json").read_text()) for c in COUNTRIES}}
    for k, fn in (("weo", fetch_weo), ("bis", fetch_bis), ("gdd", fetch_gdd_kenya)):
        raw["urls"][k], raw[k] = fn()
        retrieved[k] = S.now_utc()
    eu = [EUROSTAT_GEO.get(c[0], c[1]) for c in COUNTRIES if "eurostat" in json.dumps(raw["country"][c[3]]["variables"]["pension_spending"]["data"].get("inputs", ""))]
    oe = [c[0] for c in COUNTRIES if "oecd" in json.dumps(raw["country"][c[3]]["variables"]["pension_spending"]["data"].get("inputs", "")).lower()]
    raw["urls"]["estat"], raw["estat"] = fetch_eurostat(eu); retrieved["estat"] = S.now_utc()
    raw["urls"]["socx"], raw["socx"] = fetch_socx(oe); retrieved["socx"] = S.now_utc()
    raw["urls"]["etk"], raw["etk"] = fetch_etk(); retrieved["etk"] = S.now_utc()
    raw["wpp"] = S.fetch_wpp_bulk(); retrieved["wpp"] = S.now_utc()
    files, errs = {}, []
    for c in COUNTRIES:
        try:
            h = build_country(c, c[0], raw, retrieved)
            e = check(h, raw["country"][c[3]])
            errs += [f"{c[3]}: {x}" for x in e]
            files[c[3]] = h
        except HistoryError as exc:
            errs.append(f"{c[3]}: {exc}")
    if errs:
        print("History build FAILED, nothing written:\n  " + "\n  ".join(errs), file=sys.stderr)
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=OUT.parent))
    for slug, h in files.items():
        (tmp / f"{slug}.json").write_text(json.dumps(h, separators=(",", ":"), ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8", newline="\n")
    for slug in files:
        os.replace(tmp / f"{slug}.json", OUT / f"{slug}.json")
    tmp.rmdir()
    print(f"History files written: {len(files)} to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
