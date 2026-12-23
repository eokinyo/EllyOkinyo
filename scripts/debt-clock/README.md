# Debt clock data pipeline (schema 1.1.0: schema, source check, samples)

Data side of the debt clock at ellyokinyo.com/debt-clock. Board issues:
[#143 the page](https://github.com/eokinyo/team-ops/issues/143) and
[#144 the pipeline](https://github.com/eokinyo/team-ops/issues/144).
This delivers the JSON schema the page is built against, a live source check
for the 11 v1 countries (Finland, Sweden, Norway, Denmark, Germany, France,
Italy, United Kingdom, United States, Japan, Kenya), and sample files.
The fetch, validate and write scripts and the weekly schedule come in the next
steps of #144.

Schema 1.1.0 is built from Ciru's spec on #143 (approved 11 Dec 2026). It
adds deficit, net interest and pension indicators and a currency block, and
makes national currency the canonical unit for every money value.

## What is here

| Path | What |
|---|---|
| `schema/debt_clock.schema.json` | JSON Schema, draft 2020-12, for one country file (version 1.1.0) |
| `schema/debt_clock_index.schema.json` | Schema for `index.json`, the list of country files |
| `debt_clock/source_check.py` | Calls every source live and writes `output/source_check.csv` and `.md` |
| `debt_clock/sources.py` | Fetchers and parsers, one per source |
| `debt_clock/sample.py` | Reference mapping from source figures to the site JSON |
| `samples/*.json` | One schema-valid file per country, built from live responses |
| `output/source_check.csv` | The source check table: 11 countries by 21 series |
| `tests/` | Offline tests: schema, samples, parsers, FX dating, Kenya's exception, check output |
| `manual/` | Yearly manual figures with their source (US pension contributions) |

## Reproduce

```sh
./run.sh
```

It creates a virtual environment, runs the live source check (writing
`output/` and `samples/`), then the tests. The source check needs internet
access and reflects the day it runs; the sources revise their data. The
tests read the committed files and need no network.

## Variables in a country file (schema 1.1.0)

| Variable | Behaviour | Source |
|---|---|---|
| `public_debt` | ticks between two annual points, per person and total | IMF WEO `GGXWDG` (national currency), UN WPP population |
| `public_debt_pct_gdp` | static annual, projection beside it | IMF WEO `GGXWDG_NGDP` |
| `private_debt` | ticks at the pace of the last four quarters (Kenya: static) | BIS WS_TC `P` in national currency; Kenya: IMF Global Debt Database ratio times GDP |
| `deficit` | yearly counter | IMF WEO `GGXCNL`, deficit is minus net lending |
| `net_interest` | yearly counter, net of interest received | IMF WEO `GGXONLB` minus `GGXCNL` |
| `pension_contributions` | yearly counter, last published year carried forward | Finland: ETK total premium income. US: SSA (blocked from the build box, so an explicit gap). Others: gap |
| `pension_spending` | static annual | EU and Norway: Eurostat `gov_10a_exp` GF1002. UK, US, Japan: OECD SOCX. Kenya: gap |
| `population`, `old_age_dependency` | static | UN WPP 2024 bulk files |

Yearly counters start at zero on 1 January 00:00 UTC of the current year and
grow linearly to the full year figure: `rate_per_second = t1.value / seconds in the year`.

## Currency (`fx` block)

National currency is canonical: every money value in a file is in the
country's own currency. The `fx` block holds `to_eur` and `to_usd`, the number
to multiply a national currency amount by. Rates are the ECB euro foreign
exchange reference rates (`EXR`, daily, `SP00`), stated with their observation
date, the exact request URL, the series codes and the quotes used:

- `identity`: same currency (euro area to EUR, US to USD), rate 1, no date.
- `ecb_direct`: the ECB quote as published (euro area to USD).
- `ecb_inverse`: 1 divided by the ECB quote (national currency to EUR).
- `ecb_cross`: USD per EUR divided by national currency per EUR. Both quotes must share the same observation date, or the rate is a gap.

The date is the ECB observation date, not the build time; the page must show it.
**Kenya is the exception, exactly as in Ciru's spec:** the ECB publishes no KES
reference rate (the live request returns HTTP 404), so Kenya has no EUR or USD
conversion in v1. Its `fx.options` is `["national"]` and both rates are gaps
with code `no_reference_rate`. This is enforced in `sample.py`, not left to the
data: a KES quote would not change it.

## Rules the data follows

- No invented or filled-in figures. Every value comes from a live API response; a gap is an explicit object `{"value": null, "null_reason": {"code", "detail"}}`.
- Every figure lives in the variable's `inputs` list with its source URL, series code, vintage and retrieval date. Derived values name their inputs and formula.
- The page ticks by linear interpolation: `t0.value + rate_per_second * (now - t0.anchor)`, between `t0` and `t1`. The rate is `(t1 - t0)` over the seconds between the two anchors. An `anchor` is the first instant after the period ends, in UTC.
- A projection says how it was formed (`basis`): `official_projection` (IMF WEO), `trend_continuation` (private debt: the change over the last four quarters repeats, an Estimate) or `carried_forward` (last published pension year).
- Ratios and anything with no projection do not tick; their rate is a gap with code `static_by_design` or `no_official_projection`.

## Sources

| Variable | Source | Endpoint |
|---|---|---|
| Public debt, deficit, net interest | [IMF World Economic Outlook](https://www.imf.org/en/Publications/WEO), GGXWDG, GGXWDG_NGDP, GGXCNL, GGXONLB | `https://api.imf.org/external/sdmx/2.1/data/IMF.RES,WEO/` ([cross-check: DataMapper](https://www.imf.org/external/datamapper/api/v1/GGXWDG_NGDP)) |
| Private debt | [BIS total credit](https://data.bis.org/topics/TOTAL_CREDIT), dataflow WS_TC 2.0, unit XDC | `https://stats.bis.org/api/v2/data/dataflow/BIS/WS_TC/2.0/` |
| Private debt, Kenya | [IMF Global Debt Database](https://www.imf.org/en/Topics/fiscal-policy/Global-Debt-Database), F3T4_PS_POGDP_PT and B1GQ_V_XDC | `https://api.imf.org/external/sdmx/2.1/data/IMF.FAD,GDD/` |
| Pension spending | [Eurostat gov_10a_exp](https://ec.europa.eu/eurostat/databrowser/view/gov_10a_exp/default/table); [OECD SOCX](https://data-explorer.oecd.org/) | `https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/gov_10a_exp`, `https://sdmx.oecd.org/public/rest/data/` |
| Pension contributions | [ETK](https://tilastot.etk.fi/) (Finland); [SSA 2026 Trustees Report](https://www.ssa.gov/oact/TR/2026/tr2026.pdf) (US, manual yearly entry) | `https://tilastot.etk.fi/api/v1/en/ETK/` |
| FX | [ECB euro reference rates](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html) | `https://data-api.ecb.europa.eu/service/data/EXR/` |
| Population, old-age dependency (v1 source) | [UN World Population Prospects 2024](https://population.un.org/wpp/), open bulk CSV files | `https://population.un.org/wpp/assets/Excel%20Files/1_Indicator%20(Standard)/CSV_FILES/` (no token needed) |
| Population, old-age dependency (optional API, off by default) | [UN Data Portal API](https://population.un.org/dataportalapi/index.html) | `https://population.un.org/dataportalapi/api/v1/` (runs only when `UN_DATA_PORTAL_TOKEN` is set) |
| Cross-checks only | [World Bank WDI SP.POP.DPND.OL](https://data.worldbank.org/indicator/SP.POP.DPND.OL), [Eurostat spr_rec_sumt](https://ec.europa.eu/eurostat/databrowser/view/spr_rec_sumt/default/table), [OECD Table 29 D61](https://data-explorer.oecd.org/) | `https://api.worldbank.org/v2/`, `https://ec.europa.eu/eurostat/api/dissemination/`, `https://sdmx.oecd.org/public/rest/data/` |

## UN population data: bulk files are the v1 source

The v1 source for population and the old-age dependency ratio is the UN's open
bulk CSV files for World Population Prospects 2024 (population on 1 July and the
5-year age groups). They need no token. The old-age dependency ratio is computed
from the age groups and matches the World Bank value (which is itself taken
from the UN) to two decimals. The sample country files use these bulk files.

The UN Data Portal API path is kept in the code but switched off by default. It
runs only when the environment variable `UN_DATA_PORTAL_TOKEN` is set and not
empty. When the variable is missing or empty, the source check skips the API
without sending any request, and the two API rows in `output/source_check.csv`
have status `skipped` with the reason "token not configured (deferred)". The
token is read from the environment only, never from a file in the repository,
and is never printed, logged or written anywhere. To switch the API on, set the
variable in the shell or in the job environment that runs the check; do not put
it in a file in this repository.

## Pension contributions for the United States

www.ssa.gov answers HTTP 403 to automated requests, so the US figure is a
yearly manual entry: `manual/us_pension_contributions.json`, OASDI net payroll
tax contributions for 2025, 1,322,618 million US dollars, from Table III.A3 of
the 2026 OASDI Trustees Report (https://www.ssa.gov/oact/TR/2026/tr2026.pdf).
The file records the source URL, table, vintage, who entered it and when. The
input in the US sample carries the same provenance and a `manual_entry`
warning. If the file is missing or incomplete, the US is an explicit
`source_blocked` gap. Update the file once a year when the next Trustees
Report is published. The source check still records the HTTP status of the
automated SSA request.

## History files for the sparklines (schema 1.2.0, team-ops #143 Stage B)

`python -m debt_clock.history` writes `samples/history/<slug>.json`, one per country,
validated by `schema/debt_clock_history.schema.json` (additive: the 1.1.0 country files do not
change). `scripts/build-debt-clock.js` copies them to `debt-clock/data/history/` and fails if one
is missing, malformed or does not end at the card's figure.

- One source per series, no mixed back-fills, nothing filled or interpolated; a missing period is `null`.
- Public debt, share of GDP, deficit (-GGXCNL) and net interest (GGXONLB - GGXCNL): IMF WEO, from the
  first year the WEO has (US 2001) to the latest actual year. Private debt: BIS WS_TC `Q.<cc>.P.A.M.XDC.A`,
  quarterly. Kenya private debt: IMF Global Debt Database ratio x GDP, annual, with a substitute-source
  warning (the BIS has no Kenya series). Per person: divided by the UN WPP 2024 population on 1 July
  (so per person starts in 1950 at the earliest). Pension spending: Eurostat gov_10a_exp GF1002 or OECD
  SOCX, the same source as the country file. Pension contributions: Finland only (ETK). Dependency:
  UN WPP 2024, estimates to 2023 and the UN projection after that, marked `projection_from`.
- Each source entry names the request URL, series code, vintage and retrieval time.
- Gate: the run fails, and writes nothing, if a source fails, a series is empty, or a series' last
  official point differs from the country file (period and value). Files are written to a temporary
  folder first, then swapped in.

## Comparison file for /debt-clock/compare/ (schema 1.2.0, team-ops #143 Stage C)

`python -m debt_clock.compare` writes `samples/compare.json`, validated by
`schema/debt_clock_compare.schema.json`. The build copies it to `debt-clock/data/compare.json` and
fails if it is missing, if any of the 11 countries is missing from a series, or if a public debt
line does not pass through the card's official figure.

- Public debt, % of GDP: IMF WEO `GGXWDG_NGDP`, from the first WEO year (US 2001) to the WEO's latest
  year; years after the latest actual are marked `projection_from` (drawn dashed).
- Private debt, % of GDP: BIS WS_TC `Q.<cc>.P.A.M.770.A` (total credit to households and non-financial
  companies, market value), the fourth quarter of each year. Kenya: IMF Global Debt Database
  `F3T4_PS_POGDP_PT`, annual, with a substitute-source warning.
- USD per person: debt in national currency (WEO `GGXWDG`; BIS `XDC`; Kenya GDD ratio x GDD GDP) divided
  by that year's IMF implied rate (WEO `NGDP` / `NGDPD`, same vintage) and by the UN WPP 2024 population
  on 1 July. No inflation adjustment. Starts in 1980, the first year with an implied rate.
- One source per series, nothing filled in; a missing year is `null`.
- Gate: the run stops and writes nothing if a source fails, a country is missing, the WEO latest actual
  year or value differs from the card, or USD per person x the rate differs from the card's per person
  figure. Written to a temporary file, then swapped in.

## Failing loudly

A 400 or 404 from a source raises and stops the run, and a core source that
returns no rows fails the build (`SourceFailure`). Fallbacks are limited: the
IMF Global Debt Database is used for private debt only for Kenya, and OECD
SOCX for pension spending only for the UK, the US and Japan. Any other country
whose primary source has no rows gets an explicit gap, never another source.

## Decisions for review

1. Net interest sign: Rauta answered on 11 Dec 2026: keep `GGXONLB` minus `GGXCNL`, positive means interest paid. Ciru to confirm.
2. Public debt anchors: the spec's quarterly anchor (Eurostat `gov_10q_ggdebt`, BIS `G`) and ratio rule are to be built next as a separate commit. `public_debt` still runs between the last WEO actual year and the next WEO year. Norway is static (spec).
3. Japan: the last actual general government debt year is 2024, so the next projection year 2025 has already ended; the file is flagged `t1_before_generation`.
4. Age convention: the file keeps 65+ per 100 aged 15 to 64; the page derives "workers per pensioner" as 100 divided by the value.
5. Negative counters (Norway): the counter is clamped in time to [t0.anchor, t1.anchor]. Display rule: never show a minus sign; flip the label ("Budget surplus this year", "Net interest received this year") and count up the absolute value.
6. Pension contributions follow the spec (Finland and the US only). The OECD Table 29 D61 series from step 1 is kept as a cross-check row.

## Step 2: fetch, validate and write (`python -m debt_clock.pipeline`)

```sh
python -m debt_clock.pipeline                 # live sources, writes samples/
python -m debt_clock.pipeline --out DIR       # write somewhere else
python -m debt_clock.pipeline --record DIR    # also record every live response into DIR
python -m debt_clock.pipeline --max-jump 0.2  # CLI value for the 25% jump tolerance, for stock series only
python -m debt_clock.pipeline --config FILE   # another checks config (default config/pipeline.json)
```

One run fetches every official source, builds the 11 country files and
`index.json` (schema 1.1.0), the 11 history files and `compare.json` (schema
1.2.0) in a staging directory, validates them, and only then replaces the
output directory. Validation covers: JSON Schema for every file, a reason on
every gap, the history consistency gate (each series ends at the card's
figure), stale series and jump checks. If any step fails, the exit code is 1,
the previous output is left unchanged and `samples.failure.json` lists the
errors.

- **Stale series** (Rauta's decision, team-ops #144, 16 Dec 2026). A stock that
  ticks and whose last official anchor is 18 months or more old **fails the
  run**, unless the series is on the `known_stale` list in
  `config/pipeline.json`. Each entry needs `country` (slug), `series`,
  `reason`, `next_release` and `review_by` (`YYYY-MM-DD`); a missing or empty
  field, or a bad date, is a config error and fails the run. An entry whose
  `review_by` date has passed no longer exempts the series, so the run fails
  again. Every run prints the known-stale list as a warning and writes it to
  `output/pipeline_report.json` (`known_stale_list`, `known_stale_warnings`).
  Static figures (Kenya private debt, Norway public debt) do not extrapolate
  and are not checked. Japan public debt is on the list now: its last actual
  year in the IMF WEO is 2024. The next WEO database release is expected in
  April 2027 (the IMF says the WEO is published twice a year, in April and
  October); the exact day is not verified from an official IMF source.
  `review_by` is 2027-05-31.
- **Jump checks, stock series** (Rauta's decision, team-ops #144, 16 Dec 2026).
  On by default, with a tolerance of 25%. For every history series other than
  the flows below, the check compares the last official anchor with the
  official anchor before it (the previous non-null value). `--max-jump` (CLI)
  replaces the 25% for these stock series. `--max-jump` must be a finite
  number greater than 0; otherwise the run is refused.
- **Jump checks, flow series** (deficit.total and net_interest.total). A flow
  fails when `|new - old|` between its last two official anchors is greater
  than `flow_max_jump_share_of_stock` times the same country's public debt
  stock (`public_debt.total`). The default is 0.05 and is set in
  `config/pipeline.json`, with the reason beside it: the check catches unit
  and scale slips and large sign flips. Small-flow sign flips are not caught
  by design. The limit must be a finite number greater than 0. The largest real move as of
  16 Dec 2026 was the DK deficit at 3.81% of its debt stock. No exceptions
  are allowed. The debt stock is taken at the **latest** anchor
  year of the flow (2025 for most countries, 2024 for Japan). If that debt
  stock is missing or 0, the run fails; it never passes silently.
  `--max-jump` does **not** change the flow rule, because it is a relative
  tolerance and the flow limit is a share of the debt stock. Change the flow
  limit in the config instead.
- **No per-series exceptions.** Rauta allows none (16 Dec 2026). There is no
  override mechanism, and a config that contains a `jump_overrides` key is
  rejected.
- **Zero and negative anchors** (stock rule). The relative change is
  `|new - old| / |old|`, so the sign of the anchors does not matter. If the
  previous anchor is 0, the relative change is undefined: 0 to 0 passes, and
  any other new value fails.
- **Recorded data on 16 Dec 2026 under the flow rule (5%).** All 22 flows pass.

  | series | flow, previous to last | Δflow | public debt stock (latest year) | share | result |
  |---|---|---|---|---|---|
  | fi/net_interest.total | 0.182 to 0.894 bn EUR (2024 to 2025) | 0.712 bn | 249.147 bn EUR (2025) | 0.29% | pass |
  | se/net_interest.total | 8.139 to 4.077 bn SEK (2024 to 2025) | 4.062 bn | 2,295.38 bn SEK (2025) | 0.18% | pass |
  | no/net_interest.total | -175.331 to -272.292 bn NOK (2024 to 2025) | 96.962 bn | 2,976.12 bn NOK (2025) | 3.26% | pass |
  | dk/deficit.total | -123.505 to -90.924 bn DKK (2024 to 2025) | 32.581 bn | 855.20 bn DKK (2025) | 3.81% | pass |
  | uk/net_interest.total | 58.754 to 79.288 bn GBP (2024 to 2025) | 20.534 bn | 3,107.18 bn GBP (2025) | 0.66% | pass |
  | jp/deficit.total | 14,699.1 to 10,551.7 bn JPY (2023 to 2024) | 4,147.4 bn | 1,360,333 bn JPY (2024) | 0.30% | pass |
  | jp/net_interest.total | 1,382.0 to 735.5 bn JPY (2023 to 2024) | 646.5 bn | 1,360,333 bn JPY (2024) | 0.05% | pass |
  | no/deficit.total (not one of the 7) | -693.821 to -584.760 bn NOK (2024 to 2025) | 109.061 bn | 2,976.12 bn NOK (2025) | 3.66% | pass |

### Checks added after Rauta's line review (comment 7780504185)

- **Non-finite numbers.** Every staged JSON file is scanned for NaN, Infinity
  and -Infinity, and the writers use `allow_nan=False`, so such a value fails
  the run instead of being published.
- **Negative stocks.** Public debt, private debt, population and the debt
  percentages must be 0 or more in the country, history and compare files.
  Rates of change are not stocks and may be negative, as may deficit and net
  interest.
- **Compare consistency gate.** Mirrors `Compare.validate` in
  `debt-clock/compare.js`: every card's country is listed, every series is
  present and ends on a value, sources are dated https URLs, and the public
  % of GDP line passes through each card's official figure (tolerance 0.0006).
- **KES probe.** Only HTTP 404 is accepted as the finding that the ECB
  publishes no KES rate. Any other status, including 5xx, fails the run.
- **Failure report.** When the history or compare build fails, its error
  messages are kept in `<out>.failure.json`.
- **Truncated BIS body.** A BIS CSV row that is cut short raises
  `TruncatedSourceError` with the row number, instead of a `TypeError`.
- **Previous output and the jump check.** The jump check compares consecutive
  official anchors inside each history file, so it does not depend on a
  previous output and a first run is checked like any other. A missing history
  file fails schema validation.
- **Site data folder.** `--out` inside `debt-clock/data` is refused (exit 2)
  unless `--publish-to-site` is given.
- **Publish.** If the final swap fails, `<out>.previous` is moved back. If
  that restore also fails, the backup is left in place and the error names it.

### Recorded sample responses

`tests/fixtures/recorded/` holds the live official responses recorded on
16 Dec 2026 by `--record`. `manifest.json` lists each request (method, URL,
status, ETag and Last-Modified) and `bodies/` holds the response bytes, gzip
compressed. Request headers are never recorded, so no token can end up in a
fixture. The two UN WPP bulk files are large, so only the rows the pipeline
reads are kept (the 11 countries, Medium variant), copied unchanged; the
manifest marks them as filtered. `tests/test_pipeline.py` replays these
recordings with no network; a request that was not recorded raises.

## Licence

MIT, see `LICENSE`.

## Step 3: weekly schedule and failure alert

`.github/workflows/debt-clock-weekly.yml` runs every Monday at 04:17 UTC
(06:17 Helsinki in winter) and can also be started by hand
(`workflow_dispatch`). It checks out `main`, installs the requirements, runs
the offline tests, then runs `python -m debt_clock.weekly refresh`.

- **Refresh.** The pipeline writes to `scripts/debt-clock/weekly-stage`.
  The pipeline's jump check compares consecutive official anchors inside each
  history file; it does not compare with the published site data. If it fails,
  nothing is staged, `weekly-stage.failure.json` holds the errors, and the job
  fails.
- **Data pull request.** If the staged data differs from `debt-clock/data` or
  `samples/` in anything other than the run timestamps (`generated_at`,
  `retrieved_at`), the files are copied to both places, committed on the
  branch `debt-clock-weekly-data`, and a pull request into `main` is opened,
  or the open one is updated. The data branch belongs to the workflow and is
  rebuilt from `main` each week, so it is replaced with `--force-with-lease`.
  Nothing is pushed to `main`; a reviewer merges the pull request.
- **Failure alert.** If any step fails, the job fails and
  `python -m debt_clock.weekly alert` opens an issue titled
  "Debt clock weekly refresh failed" in this repository, labelled
  `debt-clock-alert`, with the errors and a link to the run. If that issue is
  already open, it adds a comment instead. The issue or comment names the
  step that failed (from the workflow's step outcomes; a `cancelled` step,
  for example after a timeout, counts as failed), so a failure in the
  offline tests or setup is named even though no failure report exists. Only the built-in `GITHUB_TOKEN`
  and the `gh` CLI are used: no email, chat or outside service, and no new
  secrets. The optional UN token is read from the environment only.
- **Permissions.** The workflow defaults to `contents: read`; the job asks for
  `contents: write`, `pull-requests: write` and `issues: write`. Actions are
  pinned to commit SHAs.
- **Local guard.** `weekly refresh` and `weekly alert` refuse to run (exit 2)
  outside GitHub Actions, that is unless `GITHUB_ACTIONS=true`, so a local run
  cannot push a branch or open an issue.
