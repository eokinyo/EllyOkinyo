"""Yearly manual figures, entered by hand with their source, because a source blocks scripts.

The only one in v1 is the US OASDI net payroll tax contributions from the SSA Trustees
Report (decision by Rauta, 11 Dec 2026). The file is plain JSON in manual/ and holds no
secrets. Nothing here estimates or fills a value: if the file is missing or malformed the
caller gets None and the US figure stays an explicit gap.
"""
import json
from pathlib import Path

MANUAL_DIR = Path(__file__).resolve().parent.parent / "manual"
US_FILE = "us_pension_contributions.json"
REQUIRED = ("country", "indicator", "year", "value_million", "unit", "source_name", "source_url",
            "table", "vintage", "entered_by", "entered_at")


def load_us_pension_contributions(path=None):
    """Return the manual record, or None when it is absent or does not carry every field."""
    p = Path(path) if path else MANUAL_DIR / US_FILE
    if not p.exists():
        return None
    try:
        rec = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        return None
    if not isinstance(rec, dict) or any(k not in rec or rec[k] in (None, "") for k in REQUIRED):
        return None
    if rec["country"] != "USA" or not isinstance(rec["year"], int):
        return None
    if not isinstance(rec["value_million"], (int, float)) or isinstance(rec["value_million"], bool) or rec["value_million"] <= 0:
        return None
    if not str(rec["source_url"]).startswith("https://"):
        return None
    return rec
