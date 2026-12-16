"""Build schema-valid country documents from live source data (schema 1.1.0).

This is the reference mapping from source figures to the site JSON. It never
fills a gap: when an input is missing the affected value becomes an explicit
`{"value": null, "null_reason": {...}}` object. National currency is canonical
for every money value; the `fx` block carries the dated ECB reference rates.
"""
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import manual_figures, sources
from .countries import BY_ISO3, COUNTRIES, EUROSTAT_GEO
from .source_check import fx_rate_with_reason

SOCX_COUNTRIES = ("GBR", "USA", "JPN")

SCHEMA_VERSION = "1.1.0"

DEFINITIONS = {
    "public_debt": (
        "General government gross debt: all liabilities that require payment of interest or principal "
        "(IMF World Economic Outlook definition, which follows the national general government coverage; "
        "Kenya is central government only). Shown in national currency. Per person uses the UN mid-year population."),
    "public_debt_pct_gdp": (
        "General government gross debt as a share of gross domestic product (IMF World Economic Outlook, "
        "indicator GGXWDG_NGDP). Static annual value with the IMF projection beside it."),
    "private_debt": (
        "Outstanding debt of households and non-financial companies, in national currency. Where the Bank for "
        "International Settlements covers the country: BIS total credit to the private non-financial sector from all "
        "sectors, market value, quarterly; it continues at the pace of the last four quarters (an Estimate). "
        "Otherwise (Kenya): IMF Global Debt Database private sector debt (loans and debt securities) as a share of GDP "
        "times GDP in national currency, annual, static."),
    "deficit": (
        "General government deficit for the current calendar year: minus net lending/borrowing (IMF World Economic "
        "Outlook, GGXCNL), in national currency. A negative value is a surplus. The counter starts at zero on 1 January "
        "00:00 UTC and grows linearly to the full year figure."),
    "net_interest": (
        "Interest paid on public debt for the current calendar year, net of interest received: primary net "
        "lending/borrowing minus net lending/borrowing (IMF World Economic Outlook, GGXONLB minus GGXCNL), in national "
        "currency. A negative value means net interest received. The counter starts at zero on 1 January 00:00 UTC and "
        "grows linearly to the full year figure."),
    "pension_contributions": (
        "Pension contributions for the current calendar year, in national currency. Only Finland (ETK, total premium "
        "income of the earnings-related pension scheme) and the United States (SSA, OASDI payroll tax) have a verified "
        "series. The last published year is carried forward unchanged. Not comparable across countries."),
    "pension_spending": (
        "Public spending on old age as a share of GDP. EU countries and Norway: Eurostat COFOG function 10.2 old age, "
        "general government. United Kingdom, United States, Japan: OECD Social Expenditure database, public old age "
        "programmes. The two sources differ in scope and are not comparable."),
    "population": "Total population on 1 July, UN World Population Prospects, medium variant.",
    "old_age_dependency": (
        "Old-age dependency ratio: people aged 65 and over per 100 people aged 15 to 64, "
        "UN World Population Prospects, medium variant."),
}
LABELS = {
    "public_debt": "Public debt",
    "public_debt_pct_gdp": "Public debt, share of GDP",
    "private_debt": "Private debt",
    "deficit": "Government deficit this year",
    "net_interest": "Interest paid on public debt this year (net)",
    "pension_contributions": "Pension contributions this year",
    "pension_spending": "Public pension spending, share of GDP",
    "population": "Population",
    "old_age_dependency": "Old-age dependency ratio",
}

ATTR_IMF_WEO = {"source_name": "International Monetary Fund",
                "text": "Source: International Monetary Fund, World Economic Outlook, October 2026.",
                "url": "https://www.imf.org/en/Publications/WEO"}
ATTR_UN = {"source_name": "United Nations Population Division",
           "text": "Source: United Nations, Department of Economic and Social Affairs, Population Division, "
                   "World Population Prospects 2024.",
           "url": "https://population.un.org/wpp/"}
ATTR_BIS = {"source_name": "Bank for International Settlements",
            "text": "Source: Bank for International Settlements, total credit statistics.",
            "url": "https://data.bis.org/topics/TOTAL_CREDIT"}
ATTR_GDD = {"source_name": "International Monetary Fund",
            "text": "Source: International Monetary Fund, Global Debt Database.",
            "url": "https://www.imf.org/en/Topics/fiscal-policy/Global-Debt-Database"}
ATTR_ETK = {"source_name": "Finnish Centre for Pensions (ETK)",
            "text": "Source: Finnish Centre for Pensions (ETK), financing of earnings-related pensions.",
            "url": "https://www.etk.fi/en/"}
ATTR_SSA = {"source_name": "US Social Security Administration",
            "text": "Source: US Social Security Administration, Office of the Chief Actuary.",
            "url": "https://www.ssa.gov/oact/STATS/"}
ATTR_EUROSTAT = {"source_name": "Eurostat",
                 "text": "Source: Eurostat, government expenditure by function (COFOG), gov_10a_exp.",
                 "url": "https://ec.europa.eu/eurostat/databrowser/view/gov_10a_exp/default/table"}
ATTR_OECD_SOCX = {"source_name": "OECD",
                  "text": "Source: OECD, Social Expenditure database (SOCX).",
                  "url": "https://data-explorer.oecd.org/"}
ATTR_ECB = {"source_name": "European Central Bank",
            "text": "Source: European Central Bank, euro foreign exchange reference rates.",
            "url": "https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html"}


def gap(code, detail):
    return {"value": None, "null_reason": {"code": code, "detail": detail}}


def period_bounds(period):
    """('2025' | '2026-Q2') -> (period_end date, anchor datetime UTC = first instant after the period)."""
    if "-Q" in period:
        y, q = period.split("-Q")
        y, q = int(y), int(q)
        end_month = q * 3
        nxt = date(y + (1 if end_month == 12 else 0), 1 if end_month == 12 else end_month + 1, 1)
    else:
        y = int(period)
        nxt = date(y + 1, 1, 1)
    end = nxt - timedelta(days=1)
    return end, datetime(nxt.year, nxt.month, nxt.day, tzinfo=timezone.utc)


def iso_z(dt):
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_z(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def point(value, period, status, input_ids, formula=None, basis=None):
    end, anchor = period_bounds(period)
    p = {"value": value, "period": period, "period_end": end.isoformat(), "anchor": iso_z(anchor),
         "status": status, "input_ids": list(input_ids)}
    if formula:
        p["formula"] = formula
    if basis:
        p["basis"] = basis
    return p


def make_series(unit, t0, t1, rate_unit, t1_gap_detail, rate_basis="linear_interpolation",
                t1_gap_code="no_official_projection", rate_gap_code=None):
    """Series from two points. When t1 is None both t1 and the rate are explicit gaps."""
    if t1 is None:
        return {"unit": unit, "t0": t0,
                "t1": gap(t1_gap_code, t1_gap_detail),
                "rate_per_second": gap(rate_gap_code or t1_gap_code, t1_gap_detail)}
    secs = (_parse_z(t1["anchor"]) - _parse_z(t0["anchor"])).total_seconds()
    return {"unit": unit, "t0": t0, "t1": t1,
            "rate_per_second": {"value": (t1["value"] - t0["value"]) / secs, "unit": rate_unit, "basis": rate_basis}}


def quarter_back(period, n):
    y, q = period.split("-Q")
    idx = int(y) * 4 + int(q) - 1 - n
    return f"{idx // 4}-Q{idx % 4 + 1}"


class Builder:
    def __init__(self, data, generated_at):
        self.d = data
        self.generated_at = generated_at
        self.weo = data["weo"]["parsed"]
        self.wpp = data["wpp"]["parsed"]
        self.weo_meta = data["datamapper_meta"].get("GGXWDG_NGDP", {})

    # ---- inputs
    def _weo_input(self, iso3, ind, year, input_id, label, unit, scale=1.0, ncu=False):
        rec = self.weo.get((iso3, ind))
        if not rec or year not in rec["values"]:
            return None
        if rec["reporting_months"] not in ("January/December", ""):
            raise ValueError(f"{iso3} {ind}: non-calendar reporting year {rec['reporting_months']!r}")
        if ncu and rec["unit"] != "XDC":
            raise ValueError(f"{iso3} {ind}: expected national currency (XDC), the source says {rec['unit']!r}")
        status = "actual" if rec["latest_actual"] is not None and year <= rec["latest_actual"] else "projection"
        src = sources.weo_url(indicators=(ind,), start=year, end=year, countries=[iso3])
        vint = (f"{self.weo_meta.get('source', 'World Economic Outlook')}; {rec['dataflow']}; "
                f"published {rec['publication_date'][:10]}")
        return {"id": input_id, "label": label, "value": rec["values"][year] * scale, "unit": unit,
                "period": str(year), "status": status,
                "source_name": "IMF World Economic Outlook", "source_url": src, "series_code": ind,
                "vintage": vint, "retrieved_at": self.d["weo"]["retrieved"]}

    def _pop_input(self, iso3, year, input_id):
        pj = self.wpp.get(iso3, {}).get("pop_july", {})
        if year not in pj:
            return None
        return {"id": input_id, "label": f"Population on 1 July {year}", "value": pj[year], "unit": "persons",
                "period": str(year), "status": "actual" if year <= 2023 else "projection",
                "source_name": "UN World Population Prospects 2024 (open bulk file)",
                "source_url": sources.WPP_DEMOG, "series_code": "TPopulation1July (Variant Medium)",
                "vintage": "UN WPP 2024 revision, file dated 13 Dec 2024",
                "retrieved_at": self.d["wpp"]["retrieved"],
                "derivation": "Published in thousands; multiplied by 1000"}

    # ---- variables
    def _variable(self, vid, frequency, attribution, warnings, data):
        v = {"id": vid, "label": LABELS[vid], "definition": DEFINITIONS[vid],
             "attribution": attribution, "warnings": warnings, "data": data}
        if frequency:
            v["frequency"] = frequency
        return v

    def public_debt(self, iso3):
        cur = BY_ISO3[iso3][4]
        warnings = []
        rec = self.weo.get((iso3, "GGXWDG"))
        attribution = [ATTR_IMF_WEO, ATTR_UN]
        if not rec or rec["latest_actual"] is None:
            return self._variable("public_debt", "annual", attribution, warnings,
                                  gap("not_published_by_source", "No general government debt series in the IMF World Economic Outlook."))
        la = rec["latest_actual"]
        years = [la] + ([la + 1] if (la + 1) in rec["values"] else [])
        if iso3 == "NOR":
            years = [la]  # Norway is shown static in v1 (Ciru's spec): the WEO path runs the wrong way, see warning
        inputs, totals, persons = [], [], []
        for y in years:
            debt = self._weo_input(iso3, "GGXWDG", y, f"debt_{y}",
                                   f"General government gross debt, national currency, {y}", cur, ncu=True)
            pop = self._pop_input(iso3, y, f"population_{y}")
            if not (debt and pop):
                if y == la:
                    return self._variable("public_debt", "annual", attribution, warnings,
                                          gap("not_published_by_source", "An input needed for the last actual year is missing."))
                years = [la]
                break
            inputs += [debt, pop]
            totals.append((y, debt["value"], debt["status"], [debt["id"]]))
            persons.append((y, debt["value"] / pop["value"], debt["status"], [debt["id"], pop["id"]]))
        f_pp = "debt / population"
        tot_t0 = point(totals[0][1], str(totals[0][0]), totals[0][2], totals[0][3])
        pp_t0 = point(persons[0][1], str(persons[0][0]), persons[0][2], persons[0][3], f_pp)
        tot_t1 = pp_t1 = None
        if len(totals) > 1:
            tb = "official_projection" if totals[1][2] == "projection" else None
            tot_t1 = point(totals[1][1], str(totals[1][0]), totals[1][2], totals[1][3], basis=tb)
            pp_t1 = point(persons[1][1], str(persons[1][0]), persons[1][2], persons[1][3], f_pp, basis=tb)
        detail = "The IMF World Economic Outlook has no projection for the year after the last actual."
        code = "no_official_projection"
        if iso3 == "NOR":
            code = "static_by_design"
            detail = ("Norway is shown static in v1: the World Economic Outlook level for the next year (below the last actual) "
                      "conflicts with the latest official quarterly stock, so interpolating would run the wrong way.")
            warnings.append({"code": "source_scope_differs", "detail": (
                "Norway's World Economic Outlook debt counts securities only and its quarterly official stock is strongly "
                "seasonal; the quarterly anchor (Eurostat gov_10q_ggdebt) is not used yet, so this figure is the last "
                "World Economic Outlook actual year.")})
        data = {"currency": cur,
                "per_person": make_series(f"{cur} per person", pp_t0, pp_t1, f"{cur} per person per second", detail,
                                          t1_gap_code=code),
                "total": make_series(cur, tot_t0, tot_t1, f"{cur} per second", detail, t1_gap_code=code),
                "inputs": inputs}
        if pp_t1:
            if _parse_z(pp_t1["anchor"]) <= self.generated_at:
                warnings.append({"code": "t1_before_generation", "detail": (
                    f"The next projection year {pp_t1['period']} ended before this file was built, so the "
                    f"interpolation window is in the past. The last actual year is {la}. "
                    "The page must not extrapolate beyond t1.")})
        if iso3 == "KEN":
            warnings.append({"code": "central_government_only",
                             "detail": "Kenya's IMF general government debt series covers central government only."})
        warnings.append({"code": "population_period_mismatch", "detail": (
            "Debt is a year-end stock; population is the UN estimate for 1 July of the same year.")})
        return self._variable("public_debt", "annual", attribution, warnings, data)

    def public_debt_pct_gdp(self, iso3):
        rec = self.weo.get((iso3, "GGXWDG_NGDP"))
        attribution = [ATTR_IMF_WEO]
        if not rec or rec["latest_actual"] is None:
            return self._variable("public_debt_pct_gdp", "annual", attribution, [],
                                  gap("not_published_by_source", "No debt to GDP series in the IMF World Economic Outlook."))
        la = rec["latest_actual"]
        years = [la] + ([la + 1] if (la + 1) in rec["values"] else [])
        inputs = [self._weo_input(iso3, "GGXWDG_NGDP", y, f"debt_pct_gdp_{y}",
                                  f"General government gross debt, percent of GDP, {y}", "percent of GDP") for y in years]
        pts = [point(i["value"], i["period"], i["status"], [i["id"]],
                     basis="official_projection" if i["status"] == "projection" else None) for i in inputs]
        series = make_series("percent of GDP", pts[0], pts[1] if len(pts) > 1 else None, "percent of GDP per second",
                             "The IMF World Economic Outlook has no projection for the year after the last actual.",
                             rate_gap_code="static_by_design")
        if len(pts) > 1:
            series["rate_per_second"] = gap("static_by_design", "A ratio is shown as a static annual value; it does not tick.")
        warnings = []
        if iso3 == "KEN":
            warnings.append({"code": "central_government_only",
                             "detail": "Kenya's IMF general government debt series covers central government only."})
        return self._variable("public_debt_pct_gdp", "annual", attribution, warnings,
                              {"unit": "percent of GDP", "series": series, "inputs": inputs})

    def private_debt(self, iso3):
        iso2, cur = BY_ISO3[iso3][1], BY_ISO3[iso3][4]
        warnings = [{"code": "population_period_mismatch", "detail": (
            "Debt is a stock at the end of the period; population is the UN estimate for 1 July of the same year.")}]
        bis = self.d["bis"]["parsed"].get((iso2, "P", "XDC"))
        no_proj = ("No official projection: neither the BIS nor the IMF Global Debt Database publishes one, "
                   "so this figure is shown as of its date and does not tick.")
        if bis:
            if bis["unit_measure"] != cur:
                raise ValueError(f"{iso3}: BIS unit {bis['unit_measure']!r} differs from the national currency {cur!r}")
            period = bis["period"]
            y0 = int(period[:4])
            pop0 = self._pop_input(iso3, y0, f"population_{y0}")
            if not pop0:
                return self._variable("private_debt", "quarterly", [ATTR_BIS, ATTR_UN], warnings,
                                      gap("not_published_by_source", "Population needed for the per person figure is missing."))
            mult = 10 ** bis["unit_mult"]
            total0 = bis["value"] * mult
            key = lambda per: per.lower().replace("-", "_")
            src = sources.bis_url(measure_codes=("XDC",), borrowers=("P",), countries=[iso3])

            def bis_input(per, val):
                return {"id": "private_debt_" + key(per), "label": f"Credit to the private non-financial sector, all sectors, market value, {cur}, {per}",
                        "value": val * mult, "unit": cur, "period": per, "status": "actual",
                        "source_name": "BIS total credit statistics", "source_url": src,
                        "series_code": f"WS_TC Q.{iso2}.P.A.M.XDC.A", "vintage": f"BIS WS_TC 2.0, latest observation {period}",
                        "retrieved_at": self.d["bis"]["retrieved"],
                        "derivation": "Published in billions of national currency (unit multiplier 9)"}
            inp0 = bis_input(period, bis["value"])
            prior = quarter_back(period, 4)
            inputs = [inp0, pop0]
            t0_tot = point(total0, period, "actual", [inp0["id"]])
            t0_pp = point(total0 / pop0["value"], period, "actual", [inp0["id"], pop0["id"]], "private_debt / population")
            t1_tot = t1_pp = None
            detail = ("The stock four quarters earlier is missing, so the pace of the past year cannot be computed "
                      "and the figure does not tick.")
            if prior in bis["history"]:
                inpp = bis_input(prior, bis["history"][prior])
                inputs.append(inpp)
                delta = total0 - inpp["value"]
                p1 = f"{y0 + 1}-Q{period[-1]}"
                form = "private_debt(t0) + (private_debt(t0) - private_debt(four quarters earlier))"
                t1_tot = point(total0 + delta, p1, "projection", [inp0["id"], inpp["id"]], form, basis="trend_continuation")
                pop1 = self._pop_input(iso3, y0 + 1, f"population_{y0 + 1}")
                if pop1:
                    inputs.append(pop1)
                    t1_pp = point((total0 + delta) / pop1["value"], p1, "projection", [inp0["id"], inpp["id"], pop1["id"]],
                                  form + " / population", basis="trend_continuation")
                detail = "No official projection exists; the page extends the pace of the past four quarters as an Estimate."
                warnings.insert(0, {"code": "trend_extrapolation", "detail": (
                    "No forecast exists. The clock continues at the change over the last four quarters, "
                    "so the page must say that the pace of the past year continues.")})
            data = {"currency": cur,
                    "per_person": make_series(f"{cur} per person", t0_pp, t1_pp, f"{cur} per person per second",
                                              "Population for the projection year is missing." if t1_tot and not t1_pp else detail,
                                              rate_basis="trend_last_four_quarters",
                                              t1_gap_code="not_published_by_source" if t1_tot and not t1_pp else "no_official_projection"),
                    "total": make_series(cur, t0_tot, t1_tot, f"{cur} per second", detail, rate_basis="trend_last_four_quarters"),
                    "inputs": inputs}
            return self._variable("private_debt", "quarterly", [ATTR_BIS, ATTR_UN], warnings, data)
        # IMF Global Debt Database fallback (SDMX): ratio times GDP in national currency, same year.
        # Only Kenya uses it. For any other country a missing BIS series is an explicit gap,
        # never a silent switch to another source.
        if iso3 != "KEN":
            return self._variable("private_debt", "quarterly", [ATTR_BIS, ATTR_UN], warnings, gap(
                "not_published_by_source",
                "The BIS total credit series has no rows for this country in this build. The IMF Global Debt "
                "Database fallback is used for Kenya only, so this value is left as a gap."))
        gdd = self.d["gdd"]["parsed"]
        pct_s = gdd.get((iso3, "F3T4_PS_POGDP_PT"), {})
        gdp_s = gdd.get((iso3, "B1GQ_V_XDC"), {})
        attribution = [ATTR_GDD, ATTR_UN]
        years = sorted(set(pct_s) & set(gdp_s))
        if not pct_s:
            return self._variable("private_debt", "annual", attribution, warnings,
                                  gap("country_not_covered", "Neither the BIS nor the IMF Global Debt Database has private debt for this country."))
        if not years:
            return self._variable("private_debt", "annual", attribution, warnings,
                                  gap("not_published_by_source", "The Global Debt Database has no GDP in national currency for a year with a private debt ratio."))
        ly = years[-1]
        pop = self._pop_input(iso3, ly, f"population_{ly}")
        if not pop:
            return self._variable("private_debt", "annual", attribution, warnings,
                                  gap("not_published_by_source", "Population for the last Global Debt Database year is missing."))
        url = sources.gdd_url([iso3])
        vint = "IMF Global Debt Database (IMF.FAD,GDD), retrieved " + self.d["gdd"]["retrieved"][:10]
        pct = {"id": f"private_debt_pct_gdp_{ly}", "label": f"Private debt, loans and debt securities, percent of GDP, {ly}",
               "value": pct_s[ly], "unit": "percent of GDP", "period": str(ly), "status": "actual",
               "source_name": "IMF Global Debt Database", "source_url": url, "series_code": "F3T4_PS_POGDP_PT",
               "vintage": vint, "retrieved_at": self.d["gdd"]["retrieved"]}
        gdp = {"id": f"gdp_{ly}", "label": f"GDP, current prices, national currency, {ly}",
               "value": gdp_s[ly], "unit": cur, "period": str(ly), "status": "actual",
               "source_name": "IMF Global Debt Database", "source_url": url, "series_code": "B1GQ_V_XDC",
               "vintage": vint, "retrieved_at": self.d["gdd"]["retrieved"]}
        total = pct["value"] / 100.0 * gdp["value"]
        formula = "private_debt_pct_gdp / 100 * gdp"
        t0_tot = point(total, str(ly), "actual", [pct["id"], gdp["id"]], formula)
        t0_pp = point(total / pop["value"], str(ly), "actual", [pct["id"], gdp["id"], pop["id"]], formula + " / population")
        warnings.insert(0, {"code": "annual_series", "detail": (
            "Annual series from the IMF Global Debt Database; the latest year is older than the BIS quarterly series used elsewhere. "
            "Total private sector only, shown static.")})
        data = {"currency": cur,
                "per_person": make_series(f"{cur} per person", t0_pp, None, f"{cur} per person per second", no_proj),
                "total": make_series(cur, t0_tot, None, f"{cur} per second", no_proj),
                "inputs": [pct, gdp, pop]}
        return self._variable("private_debt", "annual", attribution, warnings, data)

    def _ref_year(self):
        return self.generated_at.year

    def _counter(self, vid, iso3, year, total_value, input_ids, formula, inputs, status, basis, warnings, attribution):
        cur = BY_ISO3[iso3][4]
        _, a1 = period_bounds(str(year))
        a0 = datetime(year, 1, 1, tzinfo=timezone.utc)
        t1 = point(total_value, str(year), status, input_ids, formula, basis=basis)
        secs = (a1 - a0).total_seconds()
        series = {"unit": cur,
                  "t0": {"value": 0, "period": str(year), "anchor": iso_z(a0), "status": "counter_start"},
                  "t1": t1,
                  "rate_per_second": {"value": total_value / secs, "unit": f"{cur} per second",
                                      "basis": "linear_to_full_year_figure"}}
        data = {"currency": cur, "counter_year": year, "total": series, "inputs": inputs}
        return self._variable(vid, "annual", attribution, warnings, data)

    def deficit(self, iso3):
        y = self._ref_year()
        cur = BY_ISO3[iso3][4]
        ncl = self._weo_input(iso3, "GGXCNL", y, f"net_lending_{y}",
                              f"General government net lending (+) / borrowing (-), national currency, {y}", cur, ncu=True)
        if not ncl:
            return self._variable("deficit", "annual", [ATTR_IMF_WEO], [], gap(
                "not_published_by_source", f"The IMF World Economic Outlook has no net lending/borrowing value for {y}."))
        warnings = [{"code": "surplus_is_negative", "detail": (
            "The value is minus net lending/borrowing, so a negative value is a surplus (the counter then runs backwards).")}]
        if iso3 == "KEN":
            warnings.append({"code": "central_government_only",
                             "detail": "Kenya's IMF general government series covers central government only."})
        return self._counter("deficit", iso3, y, -ncl["value"], [ncl["id"]], "-net_lending", [ncl], ncl["status"],
                             "official_projection" if ncl["status"] == "projection" else None, warnings, [ATTR_IMF_WEO])

    def net_interest(self, iso3):
        y = self._ref_year()
        cur = BY_ISO3[iso3][4]
        ncl = self._weo_input(iso3, "GGXCNL", y, f"net_lending_{y}",
                              f"General government net lending (+) / borrowing (-), national currency, {y}", cur, ncu=True)
        prim = self._weo_input(iso3, "GGXONLB", y, f"primary_balance_{y}",
                               f"General government primary net lending (+) / borrowing (-), national currency, {y}", cur, ncu=True)
        if not (ncl and prim):
            return self._variable("net_interest", "annual", [ATTR_IMF_WEO], [], gap(
                "not_published_by_source", f"The IMF World Economic Outlook has no net lending or primary balance value for {y}."))
        warnings = [{"code": "net_interest_net_of_receipts", "detail": (
            "Net of interest received: the IMF series gives interest paid minus interest received. "
            "A negative value means the government receives more interest than it pays.")}]
        if iso3 == "KEN":
            warnings.append({"code": "central_government_only",
                             "detail": "Kenya's IMF general government series covers central government only."})
        status = "projection" if "projection" in (ncl["status"], prim["status"]) else "actual"
        return self._counter("net_interest", iso3, y, prim["value"] - ncl["value"], [prim["id"], ncl["id"]],
                             "primary_balance - net_lending", [prim, ncl], status,
                             "official_projection" if status == "projection" else None, warnings, [ATTR_IMF_WEO])

    def pension_contributions(self, iso3):
        y = self._ref_year()
        if iso3 == "FIN":
            etk = self.d["etk"]
            if not etk["parsed"]:
                return self._variable("pension_contributions", "annual", [ATTR_ETK], [],
                                      gap("source_error", "The ETK statistical database returned no premium income values."))
            yr = max(etk["parsed"])
            inp = {"id": f"premium_income_{yr}", "label": f"Total premium income of the earnings-related pension scheme, {yr}",
                   "value": etk["parsed"][yr] * 1e6, "unit": "EUR", "period": str(yr), "status": "actual",
                   "source_name": "ETK, Finnish Centre for Pensions", "source_url": etk["url"],
                   "series_code": "aikas02_maksutulo: Maksutulo 508 (Total premium income), Eläkelaki 825 (Total)",
                   "vintage": ("ETK statistical database, table updated " + etk["updated"]) if etk.get("updated") else "ETK statistical database (update date not reported by the API)", "retrieved_at": etk["retrieved"],
                   "derivation": "Published in million euros; multiplied by 1,000,000"}
            carried = yr < y
            warnings = [{"code": "carried_forward", "detail": (
                f"The last published year is {yr}. That figure is carried forward unchanged as the full year {y} figure.")}] if carried else []
            return self._counter("pension_contributions", iso3, y, inp["value"], [inp["id"]],
                                 f"{yr} figure carried forward unchanged" if carried else None, [inp],
                                 "projection" if carried else "actual", "carried_forward" if carried else None,
                                 warnings, [ATTR_ETK])
        if iso3 == "USA":
            ss = self.d["ssa"]
            man = manual_figures.load_us_pension_contributions()
            if man is None:
                return self._variable("pension_contributions", "annual", [ATTR_SSA], [], gap(
                    "source_blocked", f"The Social Security Administration answered HTTP {ss['status']} to an automated request on the "
                    "date of this build, and no manual yearly figure from the SSA Trustees Report is on file, so no figure was taken."))
            yr = man["year"]
            inp = {"id": f"payroll_tax_{yr}", "label": f"OASDI net payroll tax contributions, combined OASI and DI Trust Funds, {yr} (manual entry)",
                   "value": man["value_million"] * 1e6, "unit": "USD", "period": str(yr), "status": "actual",
                   "source_name": man["source_name"], "source_url": man["source_url"],
                   "series_code": man["table"], "vintage": man["vintage"],
                   "retrieved_at": man["entered_at"] + "T00:00:00Z",
                   "derivation": f"Manual yearly entry from the Trustees Report (manual/{manual_figures.US_FILE}); published in millions of US dollars, multiplied by 1,000,000"}
            carried = yr < y
            warnings = [{"code": "carried_forward", "detail": (
                f"The last published year is {yr}. That figure is carried forward unchanged as the full year {y} figure.")}] if carried else []
            warnings.append({"code": "manual_entry", "detail": (
                f"Entered by hand from the SSA Trustees Report ({man['entered_by']}, {man['entered_at']}), because the SSA site "
                "blocks automated requests. Scope is OASDI payroll tax only; not comparable with Finland.")})
            return self._counter("pension_contributions", iso3, y, inp["value"], [inp["id"]],
                                 f"{yr} figure carried forward unchanged" if carried else None, [inp],
                                 "projection" if carried else "actual", "carried_forward" if carried else None,
                                 warnings, [ATTR_SSA])
        return self._variable("pension_contributions", "annual", [ATTR_ETK, ATTR_SSA], [], gap(
            "not_published_by_source", "No pension-only contribution series has been verified for this country "
            "(only Finland and the United States have one)."))

    def pension_spending(self, iso3):
        geo = EUROSTAT_GEO.get(iso3, BY_ISO3[iso3][1])
        e = self.d["estat_exp"]["parsed"].get(geo)
        warnings = [{"code": "source_scope_differs", "detail": (
            "Eurostat (COFOG old age) and OECD SOCX (public old age programmes) differ in scope; do not rank countries on this figure. "
            "The latest year differs by country.")}]
        if e:
            period = e["period"]
            inp = {"id": f"pension_spending_{period}", "label": f"General government expenditure on old age, percent of GDP, {period}",
                   "value": e["value"], "unit": "percent of GDP", "period": period, "status": "actual",
                   "source_name": "Eurostat", "source_url": self.d["estat_exp"]["url"],
                   "series_code": f"gov_10a_exp A.PC_GDP.TE.GF1002.S13.{geo}",
                   "vintage": "Eurostat gov_10a_exp" + ("; flagged provisional" if e["flag"] == "p" else ""),
                   "retrieved_at": self.d["estat_exp"]["retrieved"]}
            attribution = [ATTR_EUROSTAT]
        elif iso3 in SOCX_COUNTRIES:
            o = self.d["socx"]["parsed"].get(iso3)
            if not o:
                return self._variable("pension_spending", "annual", [ATTR_OECD_SOCX], [], gap(
                    "not_published_by_source", "The OECD Social Expenditure database has no public old age spending figure for this country."))
            period = o["period"]
            inp = {"id": f"pension_spending_{period}", "label": f"Public spending on old age, percent of GDP, {period}",
                   "value": o["value"], "unit": "percent of GDP", "period": period, "status": "actual",
                   "source_name": "OECD Social Expenditure database", "source_url": self.d["socx"]["url"],
                   "series_code": f"DSD_SOCX_AGG@DF_SOCX_AGG {iso3}.A.SOCX.PT_B1GQ.ES10._T.TP11._Z",
                   "vintage": "OECD.ELS.SPD DSD_SOCX_AGG@DF_SOCX_AGG 1.0", "retrieved_at": self.d["socx"]["retrieved"]}
            attribution = [ATTR_OECD_SOCX]
        elif iso3 == "KEN":
            return self._variable("pension_spending", "annual", [ATTR_EUROSTAT, ATTR_OECD_SOCX], [], gap(
                "country_not_covered", "Neither Eurostat (COFOG old age) nor the OECD Social Expenditure database has this figure for Kenya."))
        else:
            return self._variable("pension_spending", "annual", [ATTR_EUROSTAT], [], gap(
                "not_published_by_source", "Eurostat has no COFOG old age spending figure for this country. The OECD SOCX fallback "
                "is used only for the United Kingdom, the United States and Japan, so this value is left as a gap."))
        t0 = point(inp["value"], period, "actual", [inp["id"]])
        series = make_series("percent of GDP", t0, None, "percent of GDP per second",
                             "Neither source publishes a projection for this ratio.", rate_gap_code="static_by_design")
        series["rate_per_second"] = gap("static_by_design", "A ratio is shown as a static annual value; it does not tick.")
        return self._variable("pension_spending", "annual", attribution, warnings,
                              {"unit": "percent of GDP", "series": series, "inputs": [inp]})

    def population(self, iso3):
        y = self._ref_year()
        pop = self._pop_input(iso3, y, f"population_{y}")
        if not pop:
            data = gap("not_published_by_source", "No UN population value for this country and year.")
        else:
            data = {"unit": "persons", "latest": point(pop["value"], str(y), pop["status"], [pop["id"]]), "inputs": [pop]}
        return self._variable("population", "annual", [ATTR_UN], [], data)

    def old_age_dependency(self, iso3):
        y = self._ref_year()
        od = self.wpp.get(iso3, {}).get("oadr", {})
        if y not in od:
            data = gap("not_published_by_source", "No UN population age structure for this country and year.")
        else:
            inp = {"id": f"oadr_{y}", "label": f"Old-age dependency ratio, {y}", "value": od[y],
                   "unit": "old-age population per 100 aged 15-64", "period": str(y),
                   "status": "actual" if y <= 2023 else "projection",
                   "source_name": "UN World Population Prospects 2024 (open bulk file)",
                   "source_url": sources.WPP_AGE, "series_code": "PopTotal by AgeGrpStart (Variant Medium)",
                   "vintage": "UN WPP 2024 revision", "retrieved_at": self.d["wpp"]["retrieved"],
                   "derivation": "100 x population aged 65+ / population aged 15-64, from the 5-year age groups"}
            data = {"unit": inp["unit"], "latest": point(od[y], str(y), inp["status"], [inp["id"]]), "inputs": [inp]}
        return self._variable("old_age_dependency", "annual", [ATTR_UN], [], data)

    # ---- FX
    def _fx_doc(self, cur, to):
        fx = self.d["ecb"]
        r, why = fx_rate_with_reason(fx["rates"], cur, to)
        if r is None:
            if why == "date_mismatch":
                return gap("fx_date_mismatch", f"The ECB quotes needed for {cur} to {to} carry different observation dates, "
                           "so no cross rate is formed and the conversion is a gap.")
            return gap("source_error", f"The ECB returned no usable reference rate for {cur} to {to} on this build.")
        doc = {"from": cur, "to": to, "value": r["value"], "kind": r["kind"]}
        if r["kind"] == "identity":
            doc["derivation"] = r["derivation"]
            return doc
        doc.update({
            "date": r["date"], "source_name": "European Central Bank, euro foreign exchange reference rates",
            "source_url": sources.ecb_url([c for c, _ in r["quotes"]]),
            "vintage": f"ECB euro foreign exchange reference rates, observation date {r['date']}",
            "retrieved_at": fx["retrieved"], "derivation": r["derivation"],
            "quotes": [{"series_code": q["series_code"], "currency": c, "per_eur": q["value"], "date": q["date"]}
                       for c, q in r["quotes"]]})
        return doc

    def fx_block(self, iso3):
        cur = BY_ISO3[iso3][4]
        fx = self.d["ecb"]
        if iso3 == "KEN":
            detail = (f"The ECB publishes no reference rate for KES (HTTP {fx['kes_probe']['status']} at {fx['kes_probe']['url']} "
                      f"on {fx['retrieved'][:10]}), so Kenya has no EUR or USD conversion in v1.")
            return {"national_currency": cur, "options": ["national"],
                    "to_eur": gap("no_reference_rate", detail), "to_usd": gap("no_reference_rate", detail)}
        to_eur, to_usd = self._fx_doc(cur, "EUR"), self._fx_doc(cur, "USD")
        opts = ["national"] + (["eur"] if "value" in to_eur and to_eur["value"] else []) + (["usd"] if "value" in to_usd and to_usd["value"] else [])
        return {"national_currency": cur, "options": opts, "to_eur": to_eur, "to_usd": to_usd}

    def country_doc(self, iso3):
        _, iso2, name, slug, cur = BY_ISO3[iso3]
        notes = []
        if iso3 == "KEN":
            notes.append("Thinner data: public debt covers central government only, private debt comes from the "
                         "annual IMF Global Debt Database, pension contributions and pension spending are not available, "
                         "and there is no EUR or USD conversion because the ECB publishes no KES reference rate.")
        return {
            "schema_version": SCHEMA_VERSION,
            "generated_at": iso_z(self.generated_at),
            "country": {"iso3": iso3, "iso2": iso2, "slug": slug, "name": name, "national_currency": cur, "notes": notes},
            "fx": self.fx_block(iso3),
            "variables": {
                "public_debt": self.public_debt(iso3),
                "public_debt_pct_gdp": self.public_debt_pct_gdp(iso3),
                "private_debt": self.private_debt(iso3),
                "deficit": self.deficit(iso3),
                "net_interest": self.net_interest(iso3),
                "pension_contributions": self.pension_contributions(iso3),
                "pension_spending": self.pension_spending(iso3),
                "population": self.population(iso3),
                "old_age_dependency": self.old_age_dependency(iso3),
            },
        }


def build_index(docs, generated_at):
    countries = []
    for doc in docs:
        c = doc["country"]
        # a Gap has "value": None; real data objects have no top-level "value"
        avail = {k: ("value" not in v["data"]) for k, v in doc["variables"].items()}
        countries.append({"iso3": c["iso3"], "slug": c["slug"], "name": c["name"],
                          "file": f"{c['slug']}.json", "available": avail,
                          "currencies": doc["fx"]["options"]})
    return {"schema_version": SCHEMA_VERSION, "generated_at": iso_z(generated_at), "countries": countries}


def build_all(data, generated_at=None):
    generated_at = generated_at or datetime.now(timezone.utc).replace(microsecond=0)
    b = Builder(data, generated_at)
    docs = [b.country_doc(c[0]) for c in COUNTRIES]
    return docs, build_index(docs, generated_at)


def write_samples(docs, index, out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for d in docs:
        (out / f"{d['country']['slug']}.json").write_text(json.dumps(d, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    (out / "index.json").write_text(json.dumps(index, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
