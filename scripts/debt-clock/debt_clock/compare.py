"""Country comparison file for /debt-clock/compare/ (team-ops #143, Stage C).

Writes samples/compare.json: annual public and private debt for all 11 countries,
as % of GDP and as USD per person, from the same official sources as the cards:

  public, % of GDP          IMF WEO GGXWDG_NGDP (projection years marked)
  public, USD per person    WEO GGXWDG / implied rate / UN WPP 1 July population
  private, % of GDP         BIS WS_TC Q.<cc>.P.A.M.770.A at Q4 (Kenya: IMF GDD F3T4_PS_POGDP_PT)
  private, USD per person   BIS WS_TC P in national currency at Q4 (Kenya: GDD ratio x GDD GDP)
                            / implied rate / UN WPP 1 July population
  implied rate              WEO NGDP / NGDPD for the same year and vintage (national currency per USD)

Elly's rules (15 Dec 2026): one source per series, no back-fills, no inflation
adjustment, nothing filled or interpolated. The run fails, and writes nothing,
if a source fails, a country is missing from a series, or the latest values
disagree with the country and history files.
"""
import csv
import io
import json
import os
import sys
import tempfile
from pathlib import Path

from .countries import COUNTRIES
from . import sources as S
from .history import HistoryError, HistoryOutage, SAMPLES, SDMX_CSV, fetch_text, fetch_gdd_kenya, need, close, qindex

SCHEMA_VERSION = "1.2.0"
OUT = SAMPLES / "compare.json"
FIRST = 1980  # first WEO year, so the first year with an implied rate


def fetch_weo():
    url = S.weo_url(("GGXWDG", "GGXWDG_NGDP", "NGDP", "NGDPD"), start=FIRST, end=2026)
    return url, S.parse_weo_csv(fetch_text(url, SDMX_CSV))


def fetch_bis():
    codes = "+".join(c[1] for c in COUNTRIES if c[0] != "KEN")
    url = f"{S.BIS_BASE}Q.{codes}.P.A.M.XDC+770.A?format=csv"
    out = {}
    for row in S.bis_rows(fetch_text(url), url):
        v = S._num(row["OBS_VALUE"])
        rec = out.setdefault((row["BORROWERS_CTY"], row["UNIT_TYPE"]), {"unit_mult": int(row["UNIT_MULT"] or 0), "values": {}})
        if v is not None:
            rec["values"][row["TIME_PERIOD"]] = v
    return url, out


def q4(values):
    """Quarterly {period: v} -> annual {year: Q4 value}; years without a Q4 observation are left out."""
    return {int(p[:4]): v for p, v in values.items() if p.endswith("-Q4")}


def span(d, last, nd):
    """{year: v} -> (start, values) from the first year present to `last`; a missing year stays null."""
    ys = [y for y in d if y <= last and d[y] is not None]
    need(ys, "empty series")
    a = min(ys)
    return a, [None if d.get(y) is None else round(d[y], nd) for y in range(a, last + 1)]


def entry(start, values, last_official, src, **extra):
    need(values and values[-1] is not None, "series has no last value")
    e = {"start": start, "values": values, "last_official": last_official, "sources": src}
    e.update({k: v for k, v in extra.items() if v is not None})
    return e


def build(raw, retrieved):
    weo, bis, gdd, wpp = raw["weo"], raw["bis"], raw["gdd"], raw["wpp"]
    out = {"public_pct": {}, "public_usd": {}, "private_pct": {}, "private_usd": {}}
    countries, fx = [], {}
    for iso3, iso2, name, slug, cur in COUNTRIES:
        card = raw["country"][slug]["variables"]
        hist = raw["history"][slug]["series"]
        d, p, ng, nd = (weo.get((iso3, k)) for k in ("GGXWDG", "GGXWDG_NGDP", "NGDP", "NGDPD"))
        need(d and p and ng and nd, f"{iso3}: WEO series missing")
        la = d["latest_actual"]
        need(str(la) == card["public_debt"]["data"]["total"]["t0"]["period"], f"{iso3}: WEO latest actual {la} differs from the card")
        rate = {y: ng["values"][y] / nd["values"][y] for y in ng["values"] if nd["values"].get(y)}
        last = max(p["values"])
        rs, rv = span(rate, last, 6)
        fx[slug] = {"start": rs, "values": rv}
        pop = wpp[iso3]["pop_july"]
        a, v = span(p["values"], last, 3)
        out["public_pct"][slug] = entry(a, v, str(la), ["weo"], projection_from=str(la + 1) if last > la else None)
        usd = {y: d["values"][y] / rate[y] / pop[y] for y in d["values"] if y in rate}
        a, v = span(usd, last, 0)
        out["public_usd"][slug] = entry(a, v, str(la), ["weo", "wpp"], projection_from=str(la + 1) if last > la else None)
        # gate: latest official values equal the card
        t0p = card["public_debt_pct_gdp"]["data"]["series"]["t0"]
        need(close(p["values"][la], t0p["value"], rel=1e-9), f"{iso3}: public % of GDP {la} differs from the card")
        pp0 = card["public_debt"]["data"]["per_person"]["t0"]["value"]
        need(close(usd[la] * rate[la], pp0, rel=1e-6), f"{iso3}: public debt per person {la} differs from the card")
        if iso3 == "KEN":
            ratio, gdp = gdd.get(("KEN", "F3T4_PS_POGDP_PT"), {}), gdd.get(("KEN", "B1GQ_V_XDC"), {})
            need(ratio and gdp, "KEN: GDD series missing")
            lk = max(ratio)
            a, v = span(ratio, lk, 3)
            warn = ("Substitute source: the BIS has no Kenya series, so this is the IMF Global Debt Database (loans and debt "
                    "securities of the private sector, annual). Not comparable with the BIS series for the other countries.")
            out["private_pct"][slug] = entry(a, v, str(lk), ["gdd"], warning=warn)
            lev = {y: ratio[y] / 100 * gdp[y] for y in ratio if y in gdp}
            usd = {y: lev[y] / rate[y] / pop[y] for y in lev if y in rate}
            a, v = span(usd, lk, 0)
            out["private_usd"][slug] = entry(a, v, str(lk), ["gdd", "weo", "wpp"], warning=warn)
            need(close(usd[lk] * rate[lk], card["private_debt"]["data"]["per_person"]["t0"]["value"], rel=1e-6), "KEN: private debt per person differs from the card")
            priv_def = "Private sector loans and debt securities (IMF Global Debt Database)"
        else:
            xdc, pct = bis.get((iso2, "XDC")), bis.get((iso2, "770"))
            need(xdc and xdc["values"] and pct and pct["values"], f"{iso3}: BIS P series missing")
            ann, annp = q4(xdc["values"]), q4(pct["values"])
            lq = max(ann)
            need(lq == max(annp), f"{iso3}: BIS national-currency and % of GDP series end in different years")
            a, v = span(annp, lq, 3)
            out["private_pct"][slug] = entry(a, v, str(lq), ["bis"])
            mult = 10 ** xdc["unit_mult"]
            usd = {y: ann[y] * mult / rate[y] / pop[y] for y in ann if y in rate and y in pop}
            a, v = span(usd, lq, 0)
            out["private_usd"][slug] = entry(a, v, str(lq), ["bis", "weo", "wpp"])
            # gate: the Q4 value equals the history file's (same source, same vintage)
            h = hist["private_debt.total"]
            i = qindex(f"{lq}-Q4") - qindex(h["start"])
            need(0 <= i < len(h["values"]) and close(h["values"][i] * h["mult"], ann[lq] * mult, rel=1e-9), f"{iso3}: BIS {lq}-Q4 differs from the history file")
            priv_def = "Households and non-financial companies, market value; financial companies excluded (BIS total credit)"
        countries.append({"slug": slug, "iso3": iso3, "name": name, "currency": cur,
                          "public_coverage": d["gg_composition"] or "not reported", "public_valuation": d["debt_valuation"] or "not reported",
                          "private_definition": priv_def})
    for k, s in out.items():
        need(len(s) == len(COUNTRIES), f"{k}: {len(s)} of {len(COUNTRIES)} countries")
    src = {
        "weo": {"name": "IMF World Economic Outlook", "url": raw["urls"]["weo"], "series_code": "GGXWDG, GGXWDG_NGDP, NGDP, NGDPD",
                "vintage": raw["country"]["fi"]["variables"]["public_debt"]["data"]["inputs"][0]["vintage"], "retrieved_at": retrieved["weo"]},
        "bis": {"name": "BIS total credit statistics", "url": raw["urls"]["bis"], "series_code": "WS_TC Q.<country>.P.A.M.XDC and .770 (Q4 of each year)",
                "vintage": "BIS WS_TC 2.0", "retrieved_at": retrieved["bis"]},
        "gdd": {"name": "IMF Global Debt Database", "url": raw["urls"]["gdd"], "series_code": "F3T4_PS_POGDP_PT, B1GQ_V_XDC",
                "vintage": "IMF Global Debt Database (IMF.FAD,GDD)", "retrieved_at": retrieved["gdd"]},
        "wpp": {"name": "UN World Population Prospects 2024", "url": S.WPP_DEMOG, "series_code": "TPopulation1July (Variant Medium)",
                "vintage": "UN WPP 2024 revision", "retrieved_at": retrieved["wpp"]},
    }
    return {"schema_version": SCHEMA_VERSION, "kind": "debt_clock_compare", "generated_at": retrieved["run"],
            "sources": src, "countries": countries, "fx": fx, "series": out}


def main(argv=None, raise_outages=False):
    retrieved = {"run": S.now_utc()}
    raw = {"urls": {}, "country": {}, "history": {}}
    for c in COUNTRIES:
        raw["country"][c[3]] = json.loads((SAMPLES / f"{c[3]}.json").read_text())
        raw["history"][c[3]] = json.loads((SAMPLES / "history" / f"{c[3]}.json").read_text())
    try:
        for k, fn in (("weo", fetch_weo), ("bis", fetch_bis), ("gdd", fetch_gdd_kenya)):
            raw["urls"][k], raw[k] = fn()
            retrieved[k] = S.now_utc()
        raw["wpp"] = S.fetch_wpp_bulk()
        retrieved["wpp"] = S.now_utc()
        doc = build(raw, retrieved)
    except HistoryError as exc:
        if raise_outages and isinstance(exc, HistoryOutage):
            raise
        print(f"Compare build FAILED, nothing written: {exc}", file=sys.stderr)
        return 1
    fd, tmp = tempfile.mkstemp(dir=SAMPLES, suffix=".part")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(doc, separators=(",", ":"), ensure_ascii=False, allow_nan=False) + "\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, OUT)
    print(f"Compare file written: {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
