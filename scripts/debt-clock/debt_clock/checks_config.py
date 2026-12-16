"""Config for the stale and jump checks (config/pipeline.json).

known_stale: series that may be stale without failing the run. Each entry needs
country (slug), series, reason, next_release and review_by (YYYY-MM-DD). After
review_by the entry no longer exempts the series and the run fails again.

flow_max_jump_share_of_stock: the flow rule limit (default 0.05). It must be a
finite, positive number.

There are no per-series jump overrides: Rauta allows no exceptions (16 Dec 2026).
"""
import json
import math
from datetime import date
from pathlib import Path

CONFIG = Path(__file__).resolve().parent.parent / "config" / "pipeline.json"
FLOW_SHARE = 0.05
KNOWN_STALE_FIELDS = ("country", "series", "reason", "next_release", "review_by")


class ConfigError(RuntimeError):
    pass


def _date(text, what):
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        raise ConfigError(f"{what}: {text!r} is not a date in the form YYYY-MM-DD")


def positive_finite(value, what):
    """Return value as float if it is a finite number greater than 0, else raise ConfigError."""
    bad = ConfigError(f"{what} must be a finite number greater than 0, got {value!r}" if not isinstance(value, int)
                      or isinstance(value, bool) or abs(value) < 10 ** 20 else
                      f"{what} must be a finite number greater than 0, got an integer with {len(str(abs(value)))} digits")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise bad
    try:
        finite = math.isfinite(value)
        result = float(value)
    except OverflowError:  # an integer too large for a float, e.g. 10**400 or 1e400 written as a whole number
        raise bad
    if not finite or value <= 0 or not math.isfinite(result):
        raise bad
    return result


def load(path=None):
    p = Path(path) if path else CONFIG
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))  # accepts NaN and Infinity literals; checked below
    except (OSError, ValueError) as exc:
        raise ConfigError(f"cannot read {p}: {exc}")
    if not isinstance(cfg, dict):
        raise ConfigError(f"{p}: the config must be an object")
    if "jump_overrides" in cfg:
        raise ConfigError("jump_overrides is not supported: there are no per-series jump exceptions; remove the key")
    known = cfg.get("known_stale", [])
    if not isinstance(known, list):
        raise ConfigError("known_stale must be a list")
    seen = set()
    for i, e in enumerate(known):
        if not isinstance(e, dict):
            raise ConfigError(f"known_stale[{i}] must be an object")
        for f in KNOWN_STALE_FIELDS:
            if not isinstance(e.get(f), str) or not e[f].strip():
                raise ConfigError(f"known_stale[{i}]: field {f!r} is missing or empty")
        _date(e["review_by"], f"known_stale[{i}].review_by")
        key = (e["country"], e["series"])
        if key in seen:
            raise ConfigError(f"known_stale: duplicate entry for {key[0]}/{key[1]}")
        seen.add(key)
    share = positive_finite(cfg.get("flow_max_jump_share_of_stock", FLOW_SHARE), "flow_max_jump_share_of_stock")
    return {"known_stale": known, "flow_share": share}
