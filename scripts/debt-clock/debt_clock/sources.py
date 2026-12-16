"""Fetchers and parsers for every official source the debt clock uses.

Each fetcher returns plain Python structures and the exact request URL, so the
source check and the sample builder show the same endpoint a reader can open.
Nothing here fills, imputes or estimates a number: a missing value stays
missing and is reported as such.
"""
import csv
import gzip
import requests
import io
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .countries import BY_ISO3, EUROSTAT_GEO, ISO3, UN_LOCATION_IDS
from .http import USER_AGENT, get

WEO_BASE = "https://api.imf.org/external/sdmx/2.1/data/IMF.RES,WEO/"
DATAMAPPER = "https://www.imf.org/external/datamapper/api/v1/"
BIS_BASE = "https://stats.bis.org/api/v2/data/dataflow/BIS/WS_TC/2.0/"
WB_BASE = "https://api.worldbank.org/v2/country/"
OECD_BASE = "https://sdmx.oecd.org/public/rest/data/OECD.SDD.NAD,DSD_NAPENS@DF_TABLE29,1.0/"
ESTAT_BASE = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/spr_rec_sumt"
UN_API = "https://population.un.org/dataportalapi/api/v1/"
WPP_BULK = "https://population.un.org/wpp/assets/Excel%20Files/1_Indicator%20(Standard)/CSV_FILES/"
WPP_DEMOG = WPP_BULK + "WPP2024_Demographic_Indicators_Medium.csv.gz"
WPP_AGE = WPP_BULK + "WPP2024_PopulationByAge5GroupSex_Medium.csv.gz"

CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache"


def now_utc():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _num(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------- IMF WEO
WEO_INDICATORS = ("GGXWDG", "GGXWDG_NGDP", "GGXCNL", "GGXONLB", "NGDP", "LP")


def weo_url(indicators=WEO_INDICATORS, start=2015, end=2031, countries=None):
    countries = "+".join(countries or ISO3)
    return (f"{WEO_BASE}{countries}.{'+'.join(indicators)}.A"
            f"?startPeriod={start}&endPeriod={end}")


def parse_weo_csv(text):
    """Parse SDMX-CSV from the IMF WEO dataflow.

    Returns {(iso3, indicator): {"latest_actual": int|None, "values": {year: float},
    "scale": int, "unit": str, "reporting_months": str, "country_update": str,
    "publication_date": str, "dataflow": str}}.
    """
    out = {}
    for row in csv.DictReader(io.StringIO(text)):
        key = (row["COUNTRY"], row["INDICATOR"])
        rec = out.setdefault(key, {
            "latest_actual": int(row["LATEST_ACTUAL_ANNUAL_DATA"]) if row["LATEST_ACTUAL_ANNUAL_DATA"].isdigit() else None,
            "values": {},
            "scale": int(row["SCALE"]) if row["SCALE"].lstrip("-").isdigit() else 0,
            "unit": row["UNIT"],
            "reporting_months": row["START_END_MONTHS_OF_REPORTING_YEAR"],
            "country_update": row["COUNTRY_UPDATE_DATE"],
            "publication_date": row["PUBLICATION_DATE"],
            "dataflow": row["DATAFLOW"],
            "gg_composition": row.get("FISCAL_SECTOR_GENERAL_GOVERNMENT_COMPOSITION", ""),
            "debt_valuation": row.get("FISCAL_SECTOR_VALUATION_OF_DEBT", ""),
        })
        v = _num(row["OBS_VALUE"])
        if v is not None:
            rec["values"][int(row["TIME_PERIOD"])] = v
    return out


def fetch_weo():
    url = weo_url()
    r = get(url, headers={"Accept": "application/vnd.sdmx.data+csv;version=1.0.0"})
    r.raise_for_status()
    return url, parse_weo_csv(r.text)


# ------------------------------------------------------- IMF DataMapper (JSON)
def fetch_datamapper(indicator):
    """Return (url, {iso3: {year: value}}, indicator_meta)."""
    url = f"{DATAMAPPER}{indicator}"
    r = get(url)
    r.raise_for_status()
    body = r.json()
    values = body.get("values", {}).get(indicator, {})
    meta_r = get(f"{DATAMAPPER}indicators")
    meta = meta_r.json().get("indicators", {}).get(indicator, {}) if meta_r.ok else {}
    return url, {k: {int(y): v for y, v in d.items()} for k, d in values.items()}, meta


# ------------------------------------------------------------------------ BIS
def bis_url(measure_codes=("XDC", "770"), borrowers=("P", "H", "N"), last_n=5, countries=None):
    codes = "+".join(BY_ISO3[c][1] for c in (countries or ISO3))
    key = f"Q.{codes}.{'+'.join(borrowers)}.A.M.{'+'.join(measure_codes)}.A"
    return f"{BIS_BASE}{key}?lastNObservations={last_n}&format=csv"



class TruncatedSourceError(ValueError):
    """A CSV body from an official source is cut short or malformed."""


def bis_rows(text, url="BIS WS_TC"):
    """Rows of a BIS CSV body. A row cut short (a field missing) means the body is truncated or
    malformed, and raises TruncatedSourceError with a clear message instead of a later TypeError."""
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or "TIME_PERIOD" not in reader.fieldnames or "OBS_VALUE" not in reader.fieldnames:
        raise TruncatedSourceError(f"{url}: the BIS response is not the expected CSV (header {reader.fieldnames!r}); truncated or malformed body")
    rows = []
    for n, row in enumerate(reader, start=2):
        if None in row or any(v is None for v in row.values()):
            raise TruncatedSourceError(f"{url}: BIS CSV row {n} is cut short; truncated or malformed body")
        rows.append(row)
    return rows

def parse_bis_csv(text):
    """Return {(iso2, borrower, unit_type): {"period": str, "value": float, "unit_mult": int,
    "unit_measure": str, "obs_status": str}}, keeping the latest period per series."""
    out = {}
    for row in bis_rows(text):
        key = (row["BORROWERS_CTY"], row["TC_BORROWERS"], row["UNIT_TYPE"])
        v = _num(row["OBS_VALUE"])
        if v is None:
            continue
        cur = out.get(key)
        hist = cur["history"] if cur else {}
        hist[row["TIME_PERIOD"]] = v
        if cur is None or row["TIME_PERIOD"] > cur["period"]:
            out[key] = {"period": row["TIME_PERIOD"], "value": v,
                        "unit_mult": int(row["UNIT_MULT"] or 0),
                        "unit_measure": row["UNIT_MEASURE"],
                        "obs_status": row["OBS_STATUS"], "history": hist}
        else:
            cur["history"] = hist
    return out


def fetch_bis():
    url = bis_url()
    r = get(url)
    r.raise_for_status()
    return url, parse_bis_csv(r.text)


# ----------------------------------------------------------------- World Bank
def fetch_worldbank_oadr():
    """SP.POP.DPND.OL, most recent non-empty value (mrnev=1) for the 11 countries."""
    codes = ";".join(ISO3)
    url = f"{WB_BASE}{codes}/indicator/SP.POP.DPND.OL?format=json&per_page=500&mrnev=1"
    r = get(url)
    r.raise_for_status()
    body = r.json()
    meta = body[0]
    rows = body[1] or []
    out = {}
    for row in rows:
        if row["value"] is not None:
            out[row["countryiso3code"]] = {"period": row["date"], "value": row["value"]}
    return url, out, meta.get("lastupdated")


# ---------------------------------------------------------------------- OECD
def oecd_pension_url(countries=None):
    return (f"{OECD_BASE}A.{'+'.join(countries or ISO3)}.S14.D61._Z._T.XDC.V.N.T2900?format=csv")


def parse_oecd_csv(text):
    """Return {iso3: {"period": str, "value": float, "unit_mult": int, "currency": str, "obs_status": str}}
    for the latest year per country."""
    out = {}
    for row in csv.DictReader(io.StringIO(text)):
        v = _num(row["OBS_VALUE"])
        if v is None:
            continue
        iso3 = row["REF_AREA"]
        cur = out.get(iso3)
        if cur is None or row["TIME_PERIOD"] > cur["period"]:
            out[iso3] = {"period": row["TIME_PERIOD"], "value": v,
                         "unit_mult": int(row["UNIT_MULT"] or 0),
                         "currency": row["CURRENCY"], "obs_status": row["OBS_STATUS"]}
    return out


def fetch_oecd_pension():
    url = oecd_pension_url()
    r = get(url)
    r.raise_for_status()
    return url, parse_oecd_csv(r.text)


# ------------------------------------------------------------------- Eurostat
def eurostat_url():
    geos = [EUROSTAT_GEO.get(i, BY_ISO3[i][1]) for i in ISO3]
    geo_q = "&".join(f"geo={g}" for g in geos)
    return (f"{ESTAT_BASE}?format=JSON&lang=en&{geo_q}&sptype=SCO&unit=MIO_EUR&lastTimePeriod=3")


def parse_eurostat_json(body):
    """JSON-stat 2.0 -> {geo: {"period": str, "value": float, "flag": str|None}} (latest non-null)."""
    ids = body["id"]
    size = body["size"]
    values = body.get("value", {})
    status = body.get("status", {})
    dims = body["dimension"]
    geo_idx = {code: pos for code, pos in dims["geo"]["category"]["index"].items()}
    time_idx = {code: pos for code, pos in dims["time"]["category"]["index"].items()}
    # strides
    strides = {}
    acc = 1
    for name, n in reversed(list(zip(ids, size))):
        strides[name] = acc
        acc *= n
    out = {}
    for geo, gpos in geo_idx.items():
        best = None
        for t, tpos in time_idx.items():
            flat = gpos * strides["geo"] + tpos * strides["time"]
            v = values.get(str(flat))
            if v is None:
                continue
            if best is None or t > best["period"]:
                best = {"period": t, "value": v, "flag": status.get(str(flat))}
        if best:
            out[geo] = best
    return out


def fetch_eurostat():
    url = eurostat_url()
    r = get(url)
    r.raise_for_status()
    return url, parse_eurostat_json(r.json())


# ------------------------------------------------------------------- UN WPP
def fetch_un_portal_status(token):
    """Probe the UN Data Portal API. Callers must pass a non-empty token.

    The optional API path is switched off unless UN_DATA_PORTAL_TOKEN is set;
    see source_check.check_un_api. The token comes from the environment.

    Metadata endpoints (indicators, locations) are open. The data endpoint
    answers 401 without a bearer token. With a token (read from the
    environment by the caller, never printed), the data call is attempted.
    Returns a dict with the observed facts.
    """
    res = {"indicators": {}, "locations": {}}
    if not token or not token.strip():
        raise ValueError("the UN Data Portal API needs a token; call check_un_api instead")
    headers = {"Authorization": f"Bearer {token}"}
    r = get(f"{UN_API}indicators/?format=json&pageSize=100")
    r.raise_for_status()
    for ind in r.json()["data"]:
        if ind["id"] in (49, 84):
            res["indicators"][ind["id"]] = {"shortName": ind["shortName"], "name": ind["name"]}
    for page in (1, 2, 3):
        rr = get(f"{UN_API}locations?format=json&pageNumber={page}&pageSize=100")
        rr.raise_for_status()
        for loc in rr.json()["data"]:
            if loc["iso3"] in UN_LOCATION_IDS:
                res["locations"][loc["iso3"]] = loc["id"]
    probe = f"{UN_API}data/indicators/49/locations/246/start/2026/end/2027?format=json"
    pr = get(probe, headers=headers)
    res["data_probe_url"] = probe
    res["data_probe_status"] = pr.status_code
    res["token_used"] = bool(token)
    return res


class CacheCheckError(RuntimeError):
    """The cached copy of a bulk file cannot be revalidated, so the run must stop."""


def _cached(url, name):
    """Local copy of a bulk file, refreshed when the server says the file changed.

    A cached copy is revalidated with a conditional GET (If-None-Match from the stored
    ETag, otherwise If-Modified-Since from the stored Last-Modified). Only HTTP 304
    Not Modified serves the cached copy; a 200 replaces it. Any failure raises, so a
    source outage is never hidden behind a stale copy: a network error, a failed HEAD,
    a HEAD that reports no validator, or any 4xx/5xx response. The validators live in a
    small JSON file beside the data.
    """
    CACHE_DIR.mkdir(exist_ok=True)
    path = CACHE_DIR / name
    meta_path = CACHE_DIR / (name + ".meta.json")
    meta = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text())
        except ValueError:
            meta = {}
    headers = {}
    if path.exists():
        if meta.get("etag"):
            headers["If-None-Match"] = meta["etag"]
        elif meta.get("last_modified"):
            headers["If-Modified-Since"] = meta["last_modified"]
        if not headers:
            # cached before validators were recorded: learn them with a HEAD, then revalidate below
            h = requests.head(url, headers={"User-Agent": USER_AGENT}, timeout=60, allow_redirects=True)
            if h.status_code != 200:
                raise CacheCheckError(f"HEAD {url} returned HTTP {h.status_code}; cannot revalidate the cached copy")
            meta = {"etag": h.headers.get("ETag"), "last_modified": h.headers.get("Last-Modified")}
            if meta["etag"]:
                headers["If-None-Match"] = meta["etag"]
            elif meta["last_modified"]:
                headers["If-Modified-Since"] = meta["last_modified"]
            else:
                raise CacheCheckError(f"HEAD {url} reported no ETag or Last-Modified; cannot revalidate the cached copy")
            meta_path.write_text(json.dumps(meta))
    r = get(url, headers=headers, stream=True, timeout=300)
    if path.exists() and r.status_code == 304:
        return path
    r.raise_for_status()
    tmp = path.with_suffix(".part")
    with open(tmp, "wb") as fh:
        for chunk in r.iter_content(1 << 20):
            fh.write(chunk)
    os.replace(tmp, path)
    meta_path.write_text(json.dumps({"etag": r.headers.get("ETag"), "last_modified": r.headers.get("Last-Modified")}))
    return path


def fetch_wpp_bulk():
    """UN WPP 2024 medium variant, from the open bulk CSV downloads.

    Returns {iso3: {"pop_july": {year: persons}, "oadr": {year: percent}}}.
    pop_july is TPopulation1July (reported in thousands, converted to persons).
    oadr = population aged 65+ per 100 aged 15-64, computed from the 5-year age
    groups (PopTotal, thousands). This is a derived value, not a published
    series in these files.
    """
    demog_path = _cached(WPP_DEMOG, "WPP2024_Demographic_Indicators_Medium.csv.gz")
    age_path = _cached(WPP_AGE, "WPP2024_PopulationByAge5GroupSex_Medium.csv.gz")
    wanted = set(ISO3)
    out = {i: {"pop_july": {}, "oadr": {}} for i in ISO3}
    with gzip.open(demog_path, "rt", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            if row["ISO3_code"] in wanted and row["Variant"] == "Medium":
                v = _num(row["TPopulation1July"])
                if v is not None:
                    out[row["ISO3_code"]]["pop_july"][int(row["Time"])] = v * 1000.0
    acc = {i: {} for i in ISO3}
    with gzip.open(age_path, "rt", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            iso = row["ISO3_code"]
            if iso not in wanted or row["Variant"] != "Medium":
                continue
            start = int(row["AgeGrpStart"])
            y = int(row["Time"])
            pop = _num(row["PopTotal"])
            a = acc[iso].setdefault(y, {"old": 0.0, "work": 0.0})
            if start >= 65:
                a["old"] += pop
            elif 15 <= start < 65:
                a["work"] += pop
    for iso, years in acc.items():
        for y, a in years.items():
            if a["work"] > 0:
                out[iso]["oadr"][y] = 100.0 * a["old"] / a["work"]
    return out


# ------------------------------------------------------------------ ECB FX
ECB_EXR = "https://data-api.ecb.europa.eu/service/data/EXR/"
ECB_CURRENCIES = ("USD", "JPY", "GBP", "SEK", "NOK", "DKK")


def ecb_url(currencies=ECB_CURRENCIES):
    return f"{ECB_EXR}D.{'+'.join(currencies)}.EUR.SP00.A?lastNObservations=1&format=csvdata"


def parse_ecb_csv(text):
    """ECB reference rates -> {currency: {"value": units of currency per 1 EUR, "date": 'YYYY-MM-DD',
    "series_code": 'EXR.D.USD.EUR.SP00.A'}}."""
    out = {}
    for row in csv.DictReader(io.StringIO(text)):
        v = _num(row["OBS_VALUE"])
        if v is None:
            continue
        out[row["CURRENCY"]] = {"value": v, "date": row["TIME_PERIOD"], "series_code": row["KEY"]}
    return out


def fetch_ecb_fx():
    """ECB daily euro reference rates for the currencies of the 11 countries.

    Also probes KES, which the ECB does not publish (Ciru's spec: HTTP 404), so
    Kenya's missing rate is a live finding, not an assumption.
    Returns (url, rates, kes_probe) where kes_probe = {"url": ..., "status": int}.
    """
    url = ecb_url()
    r = get(url)
    r.raise_for_status()
    rates = parse_ecb_csv(r.text)
    kes_url = ecb_url(("KES",))
    kr = get(kes_url)
    if kr.status_code != 404:
        # 404 is the expected finding (the ECB publishes no KES rate). Any other status, including a
        # server error (5xx) or a 200, is not that finding and fails the run.
        raise RuntimeError(f"KES probe {kes_url} returned HTTP {kr.status_code}; expected HTTP 404")
    return url, rates, {"url": kes_url, "status": kr.status_code}


# ---------------------------------------------------------- IMF GDD (SDMX)
GDD_BASE = "https://api.imf.org/external/sdmx/2.1/data/IMF.FAD,GDD/"


def gdd_url(countries=None, start=2015):
    return f"{GDD_BASE}{'+'.join(countries or ISO3)}.F3T4_PS_POGDP_PT+B1GQ_V_XDC.A?startPeriod={start}"


def parse_gdd_csv(text):
    """-> {(iso3, indicator): {year: value}}, empty observations are dropped (never filled)."""
    out = {}
    for row in csv.DictReader(io.StringIO(text)):
        v = _num(row["OBS_VALUE"])
        if v is None:
            continue
        out.setdefault((row["COUNTRY"], row["INDICATOR"]), {})[int(row["TIME_PERIOD"])] = v
    return out


def fetch_gdd():
    url = gdd_url()
    r = get(url, headers={"Accept": "application/vnd.sdmx.data+csv;version=1.0.0"})
    r.raise_for_status()
    return url, parse_gdd_csv(r.text)


# ------------------------------------------- Eurostat COFOG pension spending
ESTAT_EXP = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/gov_10a_exp"


def eurostat_pension_spending_url():
    geos = [EUROSTAT_GEO.get(i, BY_ISO3[i][1]) for i in ISO3]
    geo_q = "&".join(f"geo={g}" for g in geos)
    return (f"{ESTAT_EXP}?format=JSON&lang=en&{geo_q}&sector=S13&cofog99=GF1002&na_item=TE&unit=PC_GDP"
            f"&lastTimePeriod=3")


def fetch_eurostat_pension_spending():
    url = eurostat_pension_spending_url()
    r = get(url)
    r.raise_for_status()
    return url, parse_eurostat_json(r.json())


# ----------------------------------------------------------- OECD SOCX
OECD_SOCX = "https://sdmx.oecd.org/public/rest/data/OECD.ELS.SPD,DSD_SOCX_AGG@DF_SOCX_AGG,1.0/"


def oecd_socx_url(countries=None):
    return f"{OECD_SOCX}{'+'.join(countries or ISO3)}.A.SOCX.PT_B1GQ.ES10._T.TP11._Z?format=csv&lastNObservations=3"


def parse_oecd_socx_csv(text):
    out = {}
    for row in csv.DictReader(io.StringIO(text)):
        v = _num(row["OBS_VALUE"])
        if v is None:
            continue
        iso3 = row["REF_AREA"]
        cur = out.get(iso3)
        if cur is None or row["TIME_PERIOD"] > cur["period"]:
            out[iso3] = {"period": row["TIME_PERIOD"], "value": v, "obs_status": row["OBS_STATUS"]}
    return out


def fetch_oecd_socx():
    url = oecd_socx_url()
    r = get(url)
    r.raise_for_status()
    return url, parse_oecd_socx_csv(r.text)


# --------------------------------------------------- ETK (Finland) and SSA (US)
ETK_TABLE = "https://tilastot.etk.fi/api/v1/en/ETK/180tyoelakkeiden_rahoitus/40aikasarjat/aikas02_maksutulo.px"
SSA_TABLE = "https://www.ssa.gov/oact/STATS/table4a3.html"


def fetch_etk():
    """Finland: total premium income (all sectors) of the earnings-related pension scheme,
    million euros, latest years. Returns (url, {year: million_euros}, update date or None)."""
    body = {"query": [{"code": "Vuosi", "selection": {"filter": "top", "values": ["3"]}},
                      {"code": "Maksutulo", "selection": {"filter": "item", "values": ["508"]}},
                      {"code": "Eläkelaki (Vastuulaitos)", "selection": {"filter": "item", "values": ["825"]}}],
            "response": {"format": "json-stat2"}}
    from .http import post_json
    r = post_json(ETK_TABLE, body)
    r.raise_for_status()
    d = r.json()
    years = list(d["dimension"]["Vuosi"]["category"]["index"])
    # The table's own response carries no usable update date; the folder listing does.
    updated = None
    folder, table = ETK_TABLE.rsplit("/", 1)
    lr = get(folder)
    if lr.status_code == 200:
        for item in lr.json():
            if item.get("id") == table and item.get("updated"):
                updated = item["updated"][:10]
    return ETK_TABLE, {int(y): v for y, v in zip(years, d["value"]) if v is not None}, updated


def probe_ssa():
    """SSA OASDI table. Returns the HTTP status; a 403 'Access Denied' page is not parsed or retried."""
    r = get(SSA_TABLE, retries=1)
    return SSA_TABLE, r.status_code
