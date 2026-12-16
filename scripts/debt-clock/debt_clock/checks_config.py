"""Config for the stale and jump checks (config/pipeline.json).

known_stale: series that may be stale without failing the run. Each entry needs
country (slug), series, reason, next_release and review_by (YYYY-MM-DD). After
review_by the entry no longer exempts the series and the run fails again.

jump_overrides: per-series exceptions, only for real exceptions. Each needs country,
series, max_jump, reason and review_by (YYYY-MM-DD), validated like known_stale.
For a stock series max_jump is a relative change; for a flow series (deficit,
net_interest) it is a share of the public debt stock. Keyed by "<slug>/<series>".

flow_max_jump_share_of_stock: the flow rule limit (default 0.05).
"""
import json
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


def load(path=None):
    p = Path(path) if path else CONFIG
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"cannot read {p}: {exc}")
    if not isinstance(cfg, dict):
        raise ConfigError(f"{p}: the config must be an object")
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
    overrides = cfg.get("jump_overrides", [])
    if not isinstance(overrides, list):
        raise ConfigError("jump_overrides must be a list")
    ov = {}
    for i, e in enumerate(overrides):
        if not isinstance(e, dict):
            raise ConfigError(f"jump_overrides[{i}] must be an object")
        for f in ("country", "series", "reason", "review_by"):
            if not isinstance(e.get(f), str) or not e[f].strip():
                raise ConfigError(f"jump_overrides[{i}]: field {f!r} is missing or empty")
        _date(e["review_by"], f"jump_overrides[{i}].review_by")
        mj = e.get("max_jump")
        if not isinstance(mj, (int, float)) or isinstance(mj, bool) or mj <= 0:
            raise ConfigError(f"jump_overrides[{i}]: max_jump must be a positive number")
        key = f"{e['country']}/{e['series']}"
        if key in ov:
            raise ConfigError(f"jump_overrides: duplicate entry for {key}")
        ov[key] = e
    share = cfg.get("flow_max_jump_share_of_stock", FLOW_SHARE)
    if not isinstance(share, (int, float)) or isinstance(share, bool) or share <= 0:
        raise ConfigError("flow_max_jump_share_of_stock must be a positive number")
    return {"known_stale": known, "jump_overrides": ov, "flow_share": share}
