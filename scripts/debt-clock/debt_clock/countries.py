"""The 11 v1 countries named in team-ops #143 and #144 (Kenya is flagged as thinner)."""

# iso3, iso2 (BIS, Eurostat), name, slug (URL path), national currency (ISO 4217)
COUNTRIES = [
    ("FIN", "FI", "Finland", "fi", "EUR"),
    ("SWE", "SE", "Sweden", "se", "SEK"),
    ("NOR", "NO", "Norway", "no", "NOK"),
    ("DNK", "DK", "Denmark", "dk", "DKK"),
    ("DEU", "DE", "Germany", "de", "EUR"),
    ("FRA", "FR", "France", "fr", "EUR"),
    ("ITA", "IT", "Italy", "it", "EUR"),
    ("GBR", "GB", "United Kingdom", "uk", "GBP"),
    ("USA", "US", "United States", "us", "USD"),
    ("JPN", "JP", "Japan", "jp", "JPY"),
    ("KEN", "KE", "Kenya", "ke", "KES"),
]

# Eurostat uses EL/UK style codes in some datasets; for these 11 countries the
# geo code equals ISO2 except the United Kingdom, which is not an EU reporter.
EUROSTAT_GEO = {"GBR": "UK"}

# UN Data Portal location ids (verified live from the unauthenticated
# /locations endpoint; the check script re-verifies them on every run).
UN_LOCATION_IDS = {
    "FIN": 246, "SWE": 752, "NOR": 578, "DNK": 208, "DEU": 276, "FRA": 250,
    "ITA": 380, "GBR": 826, "USA": 840, "JPN": 392, "KEN": 404,
}

ISO3 = [c[0] for c in COUNTRIES]
BY_ISO3 = {c[0]: c for c in COUNTRIES}
