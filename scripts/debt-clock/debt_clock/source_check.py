"""Live source check for the 11 v1 countries.

Calls every official endpoint, then writes output/source_check.csv (one row per
country and series) and output/source_check.md (a compact matrix).

Usage:
    python -m debt_clock.source_check [--out output] [--samples DIR]

The v1 source for population and old-age dependency is the UN WPP 2024 open
bulk CSV files. The UN Data Portal API path is kept but off by default: it runs
only when UN_DATA_PORTAL_TOKEN is set and non-empty in the environment. When
the variable is missing or empty the API is skipped without any request and the
API rows record "token not configured (deferred)". The token is read from the
environment only, never from a file, and is never printed or written.
"""
import argparse
import csv
import os
from datetime import date, datetime, timezone
from pathlib import Path

from . import manual_figures, sources
from .countries import BY_ISO3, COUNTRIES, EUROSTAT_GEO, ISO3, UN_LOCATION_IDS

COLUMNS = [
    "country_iso3", "country", "series_id", "role", "source", "endpoint", "status",
    "last_actual_period", "next_projection_period", "latest_period", "latest_value",
    "unit", "vintage", "retrieved_at", "caveat",
]

# Status vocabulary: available | unavailable | skipped | error | not_applicable
# not_applicable: the source is a single-country publication (ETK is Finland only, SSA is the US
# only), so no request exists for the other countries; no request is made and none is claimed.
UN_TOKEN_ENV = "UN_DATA_PORTAL_TOKEN"
TOKEN_NOT_CONFIGURED = "token not configured (deferred)"
SERIES = [
    ("public_debt_pct_gdp", "spec"),
    ("public_debt_ncu_weo", "spec"),
    ("deficit_weo_ncu", "spec"),
    ("net_interest_weo_ncu", "spec"),
    ("population_imf_lp", "cross-check"),
    ("private_debt_bis_total_ncu", "spec"),
    ("private_debt_bis_total_pct_gdp", "spec"),
    ("private_debt_gdd_pct_gdp", "spec (fallback)"),
    ("pension_spending_eurostat", "spec"),
    ("pension_spending_oecd_socx", "spec"),
    ("pension_contrib_etk", "spec (Finland only)"),
    ("pension_contrib_ssa", "spec (US only)"),
    ("fx_to_eur", "spec"),
    ("fx_to_usd", "spec"),
    ("population_un_bulk_csv", "v1 source"),
    ("oadr_un_bulk_derived", "v1 source"),
    ("population_un_api", "optional (off by default)"),
    ("oadr_un_api", "optional (off by default)"),
    ("oadr_worldbank", "cross-check"),
    ("pension_contrib_oecd", "cross-check"),
    ("pension_contrib_eurostat", "cross-check"),
]


def _fmt(v):
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:.6g}" if abs(v) < 1e6 else f"{v:.0f}"
    return str(v)


def anchor_of(year):
    """First instant after the end of calendar year `year` (UTC)."""
    return date(year + 1, 1, 1)




def _weo_year_value(weo, iso3, ind, year):
    rec = weo.get((iso3, ind))
    if not rec or year not in rec["values"]:
        return None, rec
    return rec["values"][year], rec


def _schema_11_rows(add, data, iso3, today, roles):
    """Rows added with schema 1.1: levels in national currency, deficit, net interest, pension
    spending, Finland and US contributions, and the dated ECB reference rates."""
    weo = data["weo"]["parsed"]
    weo_url = data["weo"]["url"]
    wr = data["weo"]["retrieved"]
    cur = BY_ISO3[iso3][4]
    y = today.year
    # ---- WEO levels in national currency
    rec = weo.get((iso3, "GGXWDG"))
    sid = "public_debt_ncu_weo"
    src = "IMF World Economic Outlook, indicator GGXWDG (general government gross debt, national currency)"
    if rec and rec["latest_actual"] is not None and rec["latest_actual"] in rec["values"]:
        la = rec["latest_actual"]
        nxt = la + 1 if (la + 1) in rec["values"] else None
        add(iso3, sid, roles[sid], src, weo_url, "available", wr, last_actual_period=la,
            next_projection_period=nxt, latest_period=la, latest_value=rec["values"][la], unit=cur,
            vintage=f"{rec['dataflow']}, published {rec['publication_date'][:10]}",
            caveat="Full units (scale applied)" + ("; Kenya: central government only" if iso3 == "KEN" else ""))
    else:
        add(iso3, sid, roles[sid], src, weo_url, "unavailable", wr, unit=cur,
            caveat="No series returned or no latest-actual year given")
    # ---- deficit and net interest, current year
    for sid, label in (("deficit_weo_ncu", "deficit"), ("net_interest_weo_ncu", "net interest")):
        ncl, r1 = _weo_year_value(weo, iso3, "GGXCNL", y)
        if sid == "deficit_weo_ncu":
            src = "IMF World Economic Outlook, indicator GGXCNL (general government net lending/borrowing, national currency); deficit = minus net lending"
            val = -ncl if ncl is not None else None
            cav = ["Positive value = deficit (net borrowing); a negative value is a surplus"]
        else:
            prim, _ = _weo_year_value(weo, iso3, "GGXONLB", y)
            src = ("IMF World Economic Outlook, GGXONLB (primary net lending/borrowing) minus GGXCNL (net lending/borrowing), "
                   "national currency = net interest paid")
            val = prim - ncl if (ncl is not None and prim is not None) else None
            cav = ["Net of interest received. The value is GGXONLB minus GGXCNL (positive = net interest paid). "
                   "The spec text reads 'GGXCNL minus GGXONLB', which is the same magnitude with the opposite sign; "
                   "open question on #143"]
        if val is None or r1 is None:
            add(iso3, sid, roles[sid], src, weo_url, "unavailable", wr, unit=cur, vintage="",
                caveat=f"No WEO value for {y} returned for this country; leave null")
            continue
        la = r1["latest_actual"]
        status_note = (f"{y} is a projection (last actual {la})" if la is not None and y > la
                       else f"{y} is an actual")
        if la is not None and la < y - 1:
            cav.append(f"Last actual year is {la}; the counter year {y} is an IMF projection several years ahead")
        add(iso3, sid, roles[sid], src, weo_url, "available", wr, last_actual_period=la,
            next_projection_period=(la + 1 if la is not None else None), latest_period=y, latest_value=val,
            unit=cur, vintage=f"{r1['dataflow']}, published {r1['publication_date'][:10]}",
            caveat="; ".join(cav + [status_note]))
    # ---- pension spending, % of GDP
    geo = EUROSTAT_GEO.get(iso3, BY_ISO3[iso3][1])
    e = data["estat_exp"]["parsed"].get(geo)
    sid = "pension_spending_eurostat"
    src = "Eurostat gov_10a_exp, COFOG GF1002 (old age), general government S13, total expenditure, % of GDP"
    if e:
        add(iso3, sid, roles[sid], src, data["estat_exp"]["url"], "available", data["estat_exp"]["retrieved"],
            latest_period=e["period"], latest_value=e["value"], unit="percent of GDP", vintage="Eurostat gov_10a_exp",
            caveat="COFOG old age function: includes some non-pension old-age benefits" + ("; provisional" if e["flag"] == "p" else ""))
    else:
        add(iso3, sid, roles[sid], src, data["estat_exp"]["url"], "unavailable", data["estat_exp"]["retrieved"],
            unit="percent of GDP", vintage="Eurostat gov_10a_exp",
            caveat="No values returned in a live query that included this country (the UK and Kenya are not Eurostat reporters)")
    s = data["socx"]["parsed"].get(iso3)
    sid = "pension_spending_oecd_socx"
    src = "OECD SOCX_AGG, public (ES10) old age (TP11) spending, % of GDP"
    if s:
        add(iso3, sid, roles[sid], src, data["socx"]["url"], "available", data["socx"]["retrieved"],
            latest_period=s["period"], latest_value=s["value"], unit="percent of GDP",
            vintage="OECD.ELS.SPD DSD_SOCX_AGG@DF_SOCX_AGG 1.0",
            caveat="Old age programme scope; years lag the Eurostat series")
    else:
        add(iso3, sid, roles[sid], src, data["socx"]["url"], "unavailable", data["socx"]["retrieved"],
            unit="percent of GDP", vintage="OECD.ELS.SPD DSD_SOCX_AGG@DF_SOCX_AGG 1.0",
            caveat="No values returned in a live query that included this country")
    # ---- pension contributions: ETK (Finland), SSA (US)
    sid = "pension_contrib_etk"
    src = "ETK (Finnish Centre for Pensions), table aikas02_maksutulo, total premium income, all pension acts"
    if iso3 == "FIN":
        et = data["etk"]
        if et["parsed"]:
            yr = max(et["parsed"])
            add(iso3, sid, roles[sid], src, et["url"], "available", et["retrieved"], latest_period=yr,
                latest_value=et["parsed"][yr] * 1e6, unit="EUR",
                vintage=_etk_vintage(et.get("updated")),
                caveat="Published in million euros (scale applied). Total premium income of the earnings-related scheme "
                       "(employers, employees, self-employed, State component); not comparable with the US figure")
        else:
            add(iso3, sid, roles[sid], src, et["url"], "unavailable", et["retrieved"], unit="EUR",
                caveat="No values returned")
    else:
        add(iso3, sid, roles[sid], src, "", "not_applicable", "", caveat="Finnish scheme only; no request made for this country")
    sid = "pension_contrib_ssa"
    src = "US Social Security Administration, OASDI payroll tax contributions (Trustees Report, manual yearly figure)"
    if iso3 == "USA":
        ss = data["ssa"]
        man = manual_figures.load_us_pension_contributions()
        status_txt = f"SSA automated request from the build box: HTTP {ss['status']}"
        if man is None:
            add(iso3, sid, roles[sid], src, ss["url"], "error", ss["retrieved"], unit="USD",
                caveat=status_txt + ". No manual figure on file; the value is an explicit gap")
        else:
            add(iso3, sid, roles[sid], src, man["source_url"], "available", man["entered_at"] + "T00:00:00Z",
                latest_period=man["year"], latest_value=man["value_million"] * 1e6, unit="USD",
                vintage=man["vintage"],
                caveat=status_txt + ". Value is the manually entered figure from the Trustees Report (manual/"
                       + manual_figures.US_FILE + "), checked by " + man["entered_by"] + " on " + man["entered_at"])
    else:
        add(iso3, sid, roles[sid], src, "", "not_applicable", "", caveat="US scheme only; no request made for this country")
    # ---- FX, ECB euro reference rates
    fx = data["ecb"]
    for sid, to in (("fx_to_eur", "EUR"), ("fx_to_usd", "USD")):
        src = "ECB euro foreign exchange reference rates (EXR, daily, SP00, average)"
        if iso3 == "KEN":
            add(iso3, sid, roles[sid], src, fx["kes_probe"]["url"], "unavailable", fx["retrieved"], unit=f"{to} per KES",
                vintage="ECB EXR", caveat=f"The ECB publishes no KES reference rate (HTTP {fx['kes_probe']['status']} on the live request); "
                                          "per spec Kenya has no EUR or USD toggle in v1")
            continue
        rate = fx_rate(fx["rates"], cur, to)
        if rate is None:
            add(iso3, sid, roles[sid], src, fx["url"], "unavailable", fx["retrieved"], unit=f"{to} per {cur}",
                vintage="ECB EXR", caveat="No quote returned for this currency")
            continue
        add(iso3, sid, roles[sid], src, fx["url"], "available", fx["retrieved"], latest_period=rate["date"],
            latest_value=rate["value"], unit=f"{to} per 1 {cur}", vintage=f"ECB EXR, observation date {rate['date']}",
            caveat=rate["derivation"])


def fx_rate(rates, frm, to):
    """Rate for 1 `frm` expressed in `to` (EUR or USD) from the ECB quotes (currency per 1 EUR).

    Returns {"value", "date", "kind", "quotes", "derivation"} or None when a needed quote is missing.
    The date is the ECB observation date; a cross rate requires both quotes to share it.
    """
    def q(c):
        return rates.get(c)
    if frm == to:
        return {"value": 1.0, "date": None, "kind": "identity", "quotes": [],
                "derivation": f"Same currency ({frm}); rate is 1 by definition"}
    if to == "EUR":
        r = q(frm)
        if not r:
            return None
        return {"value": 1.0 / r["value"], "date": r["date"], "kind": "ecb_inverse", "quotes": [(frm, r)],
                "derivation": f"1 / ECB quote ({frm} per EUR)"}
    # to USD
    if frm == "EUR":
        r = q("USD")
        if not r:
            return None
        return {"value": r["value"], "date": r["date"], "kind": "ecb_direct", "quotes": [("USD", r)],
                "derivation": "ECB quote as published (USD per EUR)"}
    a, b = q(frm), q("USD")
    if not a or not b or a["date"] != b["date"]:
        return None
    return {"value": b["value"] / a["value"], "date": a["date"], "kind": "ecb_cross", "quotes": [(frm, a), ("USD", b)],
            "derivation": f"ECB quote (USD per EUR) divided by ECB quote ({frm} per EUR), both for the same date"}


def fx_rate_with_reason(rates, frm, to):
    """(rate, None) or (None, reason) where reason is 'missing_quote' or 'date_mismatch'."""
    r = fx_rate(rates, frm, to)
    if r is not None:
        return r, None
    if to == "USD" and frm not in ("EUR", "USD"):
        a, b = rates.get(frm), rates.get("USD")
        if a and b and a["date"] != b["date"]:
            return None, "date_mismatch"
    return None, "missing_quote"


def build_rows(data, today=None):
    """data: dict of fetched structures (see run_check). Returns list of row dicts."""
    today = today or datetime.now(timezone.utc).date()
    ref = today.year
    rows = []
    weo = data["weo"]["parsed"]
    weo_url = data["weo"]["url"]
    weo_vint = ""
    for rec in weo.values():
        weo_vint = f"{rec['dataflow']}, published {rec['publication_date'][:10]}"
        break
    dm = data["datamapper"]["values"]

    def add(iso3, series_id, role, source, endpoint, status, retrieved, **kw):
        row = {c: "" for c in COLUMNS}
        row.update({"country_iso3": iso3, "country": BY_ISO3[iso3][2], "series_id": series_id,
                    "role": role, "source": source, "endpoint": endpoint, "status": status,
                    "retrieved_at": retrieved})
        row.update({k: _fmt(v) for k, v in kw.items()})
        rows.append(row)

    roles = dict(SERIES)
    for iso3 in ISO3:
        iso2 = BY_ISO3[iso3][1]
        # ---- IMF WEO: public debt, GDP, population
        for sid, ind, unit in (("public_debt_pct_gdp", "GGXWDG_NGDP", "percent of GDP"),
                               ("population_imf_lp", "LP", "persons")):
            rec = weo.get((iso3, ind))
            src = f"IMF World Economic Outlook, indicator {ind}"
            if not rec or rec["latest_actual"] is None:
                add(iso3, sid, roles[sid], src, weo_url, "unavailable", data["weo"]["retrieved"],
                    unit=unit, vintage=weo_vint, caveat="No series returned or no latest-actual year given")
                continue
            la = rec["latest_actual"]
            nxt = la + 1 if (la + 1) in rec["values"] else None
            caveats = []
            # DataMapper cross-check of the same indicator
            dmv = dm.get(ind, {}).get(iso3, {}).get(la)
            wv = rec["values"].get(la)
            if dmv is not None and wv is not None:
                factor = {"GGXWDG_NGDP": 1, "LP": 1e6}[ind]
                if abs(dmv * factor - wv) > 0.005 * abs(wv) + 1e-9:
                    caveats.append(f"DataMapper value {dmv} differs from SDMX value {wv}")
                else:
                    caveats.append("DataMapper agrees")
            if sid == "public_debt_pct_gdp":
                if iso3 == "KEN":
                    caveats.append("Kenya: central government only (thinner coverage than the others)")
                else:
                    gc = rec["gg_composition"]
                    caveats.append(f"General government composition: {gc}" if gc else "")
                if nxt is None:
                    caveats.append("No projection for the year after the last actual")
                elif anchor_of(nxt) <= today:
                    caveats.append(
                        f"Stale for ticking: the next projection year {nxt} has already ended, "
                        f"so interpolating last actual {la} toward {nxt} would run past t1")
                if rec["debt_valuation"]:
                    caveats.append(f"Debt valuation: {rec['debt_valuation']}")
            if sid == "population_imf_lp" and la < today.year - 2:
                caveats.append(f"Last actual year is {la}; later years are IMF projections")
            add(iso3, sid, roles[sid], src, weo_url, "available", data["weo"]["retrieved"],
                last_actual_period=la, next_projection_period=nxt, latest_period=la,
                latest_value=wv * 1 if wv is not None else None, unit=unit, vintage=weo_vint,
                caveat="; ".join(c for c in caveats if c))
        # ---- BIS
        bis = data["bis"]["parsed"]
        bis_url = data["bis"]["url"]
        for sid, unit_type, unit in (("private_debt_bis_total_ncu", "XDC", "national currency"),
                                     ("private_debt_bis_total_pct_gdp", "770", "percent of GDP")):
            rec = bis.get((iso2, "P", unit_type))
            src = "BIS total credit statistics (WS_TC 2.0), borrowers P (private non-financial sector)"
            if not rec:
                add(iso3, sid, roles[sid], src, bis_url, "unavailable", data["bis"]["retrieved"],
                    unit=unit, vintage="BIS WS_TC 2.0",
                    caveat="No rows returned for this country in a live query that included it"
                           + ("; use the IMF Global Debt Database fallback" if iso3 == "KEN" else ""))
                continue
            val = rec["value"] * (10 ** rec["unit_mult"]) if unit_type == "XDC" else rec["value"]
            caveats = ["Quarterly, market value, adjusted for breaks, all lenders"]
            if unit_type == "XDC":
                unit = rec["unit_measure"]
                if unit != BY_ISO3[iso3][4]:
                    caveats.append(f"UNIT_MEASURE {unit} differs from the expected currency {BY_ISO3[iso3][4]}")
                prior = _quarter_back(rec["period"], 4)
                if prior in rec["history"]:
                    caveats.append(f"Stock four quarters earlier ({prior}) is available, so the four-quarter pace can be computed")
                else:
                    caveats.append(f"Stock four quarters earlier ({prior}) is missing; the clock cannot tick")
            h = bis.get((iso2, "H", unit_type))
            n = bis.get((iso2, "N", unit_type))
            if h and n and h["period"] == rec["period"] == n["period"]:
                if abs(h["value"] + n["value"] - rec["value"]) > 0.01 * rec["value"]:
                    caveats.append("Households + non-financial companies differ from total by more than 1%")
                else:
                    caveats.append("Households + non-financial companies add up to the total")
            elif not (h and n):
                caveats.append("Households or non-financial company split missing")
            add(iso3, sid, roles[sid], src, bis_url, "available", data["bis"]["retrieved"],
                latest_period=rec["period"], latest_value=val, unit=unit,
                vintage=f"BIS WS_TC 2.0, latest observation {rec['period']}",
                caveat="; ".join(caveats))
        # ---- IMF Global Debt Database (SDMX 2.1, IMF.FAD,GDD)
        gdd = data["gdd"]["parsed"]
        pct_g = gdd.get((iso3, "F3T4_PS_POGDP_PT"), {})
        gdp_g = gdd.get((iso3, "B1GQ_V_XDC"), {})
        sid = "private_debt_gdd_pct_gdp"
        gsrc = "IMF Global Debt Database, F3T4_PS_POGDP_PT (private sector debt, loans and debt securities, % of GDP) with B1GQ_V_XDC (GDP, national currency)"
        if pct_g:
            ly = max(pct_g)
            cav = ["Annual series (not quarterly); total private sector only"]
            if ly in gdp_g:
                cav.append(f"GDP in national currency for {ly} is available, so the level can be computed (ratio times B1GQ_V_XDC)")
            else:
                cav.append(f"GDP in national currency for {ly} is missing; the level cannot be computed")
            if iso3 == "KEN":
                cav.append("Kenya: this is the only private debt series; BIS does not cover Kenya")
            add(iso3, sid, roles[sid], gsrc, data["gdd"]["url"], "available", data["gdd"]["retrieved"],
                latest_period=ly, latest_value=pct_g[ly], unit="percent of GDP",
                vintage="IMF Global Debt Database, retrieved " + data["gdd"]["retrieved"][:10], caveat="; ".join(cav))
        else:
            add(iso3, sid, roles[sid], gsrc, data["gdd"]["url"], "unavailable", data["gdd"]["retrieved"],
                unit="percent of GDP", caveat="No values for this country")
        # ---- UN WPP: open bulk CSV (v1 source) comes first; the API is optional
        wpp = data["wpp"]["parsed"].get(iso3, {"pop_july": {}, "oadr": {}})
        pj = wpp["pop_july"]
        if pj and ref in pj:
            add(iso3, "population_un_bulk_csv", roles["population_un_bulk_csv"],
                "UN WPP 2024 open bulk CSV (Demographic Indicators, medium variant), column TPopulation1July",
                sources.WPP_DEMOG, "available", data["wpp"]["retrieved"],
                latest_period=max(pj), latest_value=pj[ref], unit=f"persons (value shown is for {ref})",
                vintage="WPP 2024 revision (file dated 13 Dec 2024)",
                caveat=f"v1 source. No token needed. Estimates run to 2023, medium-variant projections 2024-{max(pj)}; "
                       f"value shown is the {ref} projection")
        else:
            add(iso3, "population_un_bulk_csv", roles["population_un_bulk_csv"],
                "UN WPP 2024 open bulk CSV", sources.WPP_DEMOG, "unavailable", data["wpp"]["retrieved"],
                caveat="No rows for this country")
        od = wpp["oadr"]
        wb = data["wb"]["parsed"].get(iso3)
        if od and ref in od:
            cav = ["v1 source. No token needed. Derived here as population 65+ per 100 aged 15-64 from the WPP 5-year age groups; "
                   "not a published column in the bulk files"]
            if wb and wb["period"] in map(str, od) and int(wb["period"]) in od:
                diff = od[int(wb["period"])] - wb["value"]
                cav.append(f"Matches the World Bank value for {wb['period']} within {abs(diff):.2f} points"
                           if abs(diff) < 0.05 else f"Differs from World Bank {wb['period']} by {diff:.2f} points")
            add(iso3, "oadr_un_bulk_derived", roles["oadr_un_bulk_derived"],
                "UN WPP 2024 open bulk CSV (population by 5-year age group, medium variant), derived",
                sources.WPP_AGE, "available", data["wpp"]["retrieved"],
                latest_period=max(od), latest_value=od[ref], unit=f"old-age population per 100 aged 15-64 (value shown is for {ref})",
                vintage="WPP 2024 revision", caveat="; ".join(cav))
        else:
            add(iso3, "oadr_un_bulk_derived", roles["oadr_un_bulk_derived"],
                "UN WPP 2024 open bulk CSV", sources.WPP_AGE, "unavailable", data["wpp"]["retrieved"],
                caveat="No rows for this country")
        # ---- World Bank cross-check
        wbrec = data["wb"]["parsed"].get(iso3)
        if wbrec:
            add(iso3, "oadr_worldbank", roles["oadr_worldbank"], "World Bank WDI, SP.POP.DPND.OL",
                data["wb"]["url"], "available", data["wb"]["retrieved"],
                latest_period=wbrec["period"], latest_value=wbrec["value"],
                unit="percent of working-age population (65+ per 100 aged 15-64)",
                vintage=f"WDI, last updated {data['wb']['lastupdated']}",
                caveat="Cross-check only, not named in the spec. Retry with the mrnev=1 parameter "
                       "returned a value for all 11 countries")
        else:
            add(iso3, "oadr_worldbank", roles["oadr_worldbank"], "World Bank WDI, SP.POP.DPND.OL",
                data["wb"]["url"], "unavailable", data["wb"]["retrieved"], caveat="No value returned")
        # ---- UN WPP: Data Portal API (optional, off by default)
        un = data["un"]
        for sid, ind_id, short in (("population_un_api", 49, "TPopulation"), ("oadr_un_api", 84, "OldAgeDepRatio")):
            endpoint = f"{sources.UN_API}data/indicators/{ind_id}/locations/{UN_LOCATION_IDS[iso3]}/start/YYYY/end/YYYY"
            src = "UN Data Portal API (WPP), optional; the v1 source is the open bulk CSV"
            if un.get("skipped"):
                add(iso3, sid, roles[sid], src, endpoint, "skipped", un["retrieved"],
                    caveat=TOKEN_NOT_CONFIGURED + "; no request was sent to the UN Data Portal API")
                continue
            loc_ok = un["locations"].get(iso3) == UN_LOCATION_IDS[iso3]
            ind_ok = ind_id in un["indicators"]
            meta_note = (f"Indicator {ind_id} ({short}) and location id {UN_LOCATION_IDS[iso3]} confirmed from the open "
                         f"metadata endpoints" if loc_ok and ind_ok else "Indicator or location id not confirmed")
            if un["data_probe_status"] == 200:
                add(iso3, sid, roles[sid], src, endpoint, "available",
                    un["retrieved"], caveat=meta_note + "; data endpoint answered 200 with a token "
                    "(values not parsed in this check)")
            else:
                add(iso3, sid, roles[sid], src, endpoint, "error",
                    un["retrieved"], caveat=f"{meta_note}; data probe returned HTTP {un['data_probe_status']}")
        # ---- Pension contributions
        o = data["oecd"]["parsed"].get(iso3)
        if o:
            cur = o["currency"]
            add(iso3, "pension_contrib_oecd", roles["pension_contrib_oecd"],
                "OECD national accounts Table 29 (DSD_NAPENS@DF_TABLE29), D61 net social contributions, all domestic social insurance pension schemes",
                data["oecd"]["url"], "available", data["oecd"]["retrieved"],
                latest_period=o["period"], latest_value=o["value"] * (10 ** o["unit_mult"]),
                unit=f"{cur} (national currency, current prices)",
                vintage="OECD.SDD.NAD DSD_NAPENS@DF_TABLE29 1.0",
                caveat=(f"Year {o['period']} is the latest in the dataset; "
                        + ("estimated value; " if o["obs_status"] == "E" else "")
                        + "scope is social insurance pension schemes in national accounts, which is a definition Ciru must confirm"))
        else:
            add(iso3, "pension_contrib_oecd", roles["pension_contrib_oecd"],
                "OECD national accounts Table 29 (DSD_NAPENS@DF_TABLE29)", data["oecd"]["url"], "unavailable",
                data["oecd"]["retrieved"], vintage="OECD.SDD.NAD DSD_NAPENS@DF_TABLE29 1.0",
                caveat="No total-pension-fund-type rows returned in a live query that included this country; leave null")
        geo = EUROSTAT_GEO.get(iso3, iso2)
        e = data["estat"]["parsed"].get(geo)
        if e:
            add(iso3, "pension_contrib_eurostat", roles["pension_contrib_eurostat"],
                "Eurostat ESSPROS spr_rec_sumt, receipt type SCO (social contributions)",
                data["estat"]["url"], "available", data["estat"]["retrieved"],
                latest_period=e["period"], latest_value=e["value"] * 1e6,
                unit="EUR (current prices)", vintage="Eurostat spr_rec_sumt",
                caveat="Covers all social protection schemes, not pensions only; "
                       "Eurostat has no pension-only receipts series, so this does not meet the pension definition"
                       + ("; provisional" if e["flag"] == "p" else ""))
        else:
            add(iso3, "pension_contrib_eurostat", roles["pension_contrib_eurostat"],
                "Eurostat ESSPROS spr_rec_sumt, receipt type SCO", data["estat"]["url"], "unavailable",
                data["estat"]["retrieved"], vintage="Eurostat spr_rec_sumt",
                caveat="No values returned in a live query that included this country")
        _schema_11_rows(add, data, iso3, today, roles)
    return rows


def _quarter_back(period, n):
    from .sample import quarter_back  # imported here: sample imports this module
    return quarter_back(period, n)


def _etk_vintage(updated):
    return f"ETK statistical database, table updated {updated}" if updated else "ETK statistical database (update date not reported by the API)"


def un_token_from_env():
    """The token from the environment, or None when missing, empty or blank.

    Read from the environment only; never from a file. The value is not logged.
    """
    value = os.environ.get(UN_TOKEN_ENV)
    if value is None or not value.strip():
        return None
    return value


def check_un_api(token=None):
    """UN Data Portal API branch. Runs only when a token is configured.

    token=None means "read from the environment". Without a token the API is
    skipped and no request is sent.
    """
    tok = token if (token is not None and token.strip()) else un_token_from_env()
    if tok is None:
        return {"skipped": True, "reason": TOKEN_NOT_CONFIGURED, "indicators": {}, "locations": {},
                "data_probe_status": None, "token_used": False, "retrieved": sources.now_utc()}
    un = sources.fetch_un_portal_status(tok)
    un["skipped"] = False
    un["retrieved"] = sources.now_utc()
    return un


def run_check():
    data = {}
    t = sources.now_utc()
    url, parsed = sources.fetch_weo()
    data["weo"] = {"url": url, "parsed": parsed, "retrieved": t}
    dm, meta = {}, {}
    for ind in ("GGXWDG_NGDP", "LP"):
        u, vals, m = sources.fetch_datamapper(ind)
        dm[ind], meta[ind] = vals, m
    # values: indicator -> iso3 -> year -> value
    data["datamapper"] = {"values": dm, "retrieved": sources.now_utc()}
    data["datamapper_meta"] = meta
    url, parsed = sources.fetch_bis()
    data["bis"] = {"url": url, "parsed": parsed, "retrieved": sources.now_utc()}
    url, parsed, lu = sources.fetch_worldbank_oadr()
    data["wb"] = {"url": url, "parsed": parsed, "lastupdated": lu, "retrieved": sources.now_utc()}
    url, parsed = sources.fetch_oecd_pension()
    data["oecd"] = {"url": url, "parsed": parsed, "retrieved": sources.now_utc()}
    url, parsed = sources.fetch_eurostat()
    data["estat"] = {"url": url, "parsed": parsed, "retrieved": sources.now_utc()}
    url, rates, kes = sources.fetch_ecb_fx()
    data["ecb"] = {"url": url, "rates": rates, "kes_probe": kes, "retrieved": sources.now_utc()}
    url, parsed = sources.fetch_gdd()
    data["gdd"] = {"url": url, "parsed": parsed, "retrieved": sources.now_utc()}
    url, parsed = sources.fetch_eurostat_pension_spending()
    data["estat_exp"] = {"url": url, "parsed": parsed, "retrieved": sources.now_utc()}
    url, parsed = sources.fetch_oecd_socx()
    data["socx"] = {"url": url, "parsed": parsed, "retrieved": sources.now_utc()}
    url, parsed, updated = sources.fetch_etk()
    data["etk"] = {"url": url, "parsed": parsed, "updated": updated, "retrieved": sources.now_utc()}
    url, status = sources.probe_ssa()
    data["ssa"] = {"url": url, "status": status, "retrieved": sources.now_utc()}
    data["un"] = check_un_api()
    data["wpp"] = {"parsed": sources.fetch_wpp_bulk(), "retrieved": sources.now_utc()}
    require_core_sources(data)
    return data


class SourceFailure(RuntimeError):
    """A core source answered but returned nothing usable: stop instead of writing gaps or switching source."""


def require_core_sources(data):
    """Fail the build when a core source came back empty.

    HTTP errors already raise (raise_for_status). A 200 with no rows would otherwise
    turn into silent gaps or silent fallbacks, so it is treated as a failure too.
    """
    empty = []
    for key, label in (("weo", "IMF WEO"), ("bis", "BIS total credit"), ("gdd", "IMF Global Debt Database"),
                       ("estat_exp", "Eurostat gov_10a_exp"), ("socx", "OECD SOCX"), ("etk", "ETK premium income"),
                       ("wpp", "UN WPP bulk files")):
        if not data[key]["parsed"]:
            empty.append(label)
    if not data["ecb"]["rates"]:
        empty.append("ECB reference rates")
    if empty:
        raise SourceFailure("Core source returned no data: " + ", ".join(empty))


def write_outputs(rows, out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    order = {sid: i for i, (sid, _) in enumerate(SERIES)}
    corder = {c: i for i, c in enumerate(ISO3)}
    rows = sorted(rows, key=lambda r: (corder[r["country_iso3"]], order[r["series_id"]]))
    with open(out / "source_check.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    (out / "source_check.md").write_text(matrix_markdown(rows), encoding="utf-8")


def matrix_markdown(rows):
    """Compact matrix: countries as rows, series as columns, cell = status and latest period."""
    sids = [s for s, _ in SERIES]
    head = "| Country | " + " | ".join(sids) + " |"
    sep = "|---|" + "---|" * len(sids)
    lines = [head, sep]
    by = {(r["country_iso3"], r["series_id"]): r for r in rows}
    for iso3, _, name, _, _ in COUNTRIES:
        cells = []
        for s in sids:
            r = by.get((iso3, s))
            if not r:
                cells.append("?")
            elif r["status"] == "available":
                if s == "public_debt_pct_gdp":
                    cells.append(f"yes, actual {r['last_actual_period']}, proj {r['next_projection_period'] or 'none'}")
                elif s.startswith("fx_") and not r["latest_period"]:
                    cells.append("yes, identity (rate 1)")
                else:
                    cells.append("yes, bulk file" if s.endswith(("bulk_csv", "bulk_derived")) else f"yes, {r['latest_period']}")
            elif r["status"] == "skipped":
                cells.append("skipped, token not configured")
            elif r["status"] == "not_applicable":
                cells.append("n/a (single-country source)")
            else:
                cells.append(r["status"])
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="output")
    ap.add_argument("--samples", default=None, metavar="DIR",
                    help="also write schema-valid sample country files (from the same live responses) to DIR")
    args = ap.parse_args(argv)
    data = run_check()
    rows = build_rows(data)
    write_outputs(rows, args.out)
    print(f"wrote {len(rows)} rows to {Path(args.out) / 'source_check.csv'}")
    if args.samples:
        from . import sample
        docs, index = sample.build_all(data)
        sample.write_samples(docs, index, args.samples)
        print(f"wrote {len(docs)} country files and index.json to {args.samples}")


if __name__ == "__main__":
    main()
