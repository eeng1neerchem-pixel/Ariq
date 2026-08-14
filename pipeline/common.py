"""Shared helpers: config loading, paths, caching, Overpass access.

Every coefficient lives in config/*.yaml. Nothing numeric is hardcoded here
except retry/backoff mechanics, which are not model parameters.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
DATA = ROOT / "data"
RAW = DATA / "raw"
INTERIM = DATA / "interim"
WEB_DATA = ROOT / "web" / "public" / "data"

_RETRIES = 3
_BACKOFF_S = 5


def load_config(name: str) -> dict:
    """Load config/<name>.yaml."""
    with open(CONFIG / f"{name}.yaml") as fh:
        return yaml.safe_load(fh)


def log(msg: str, indent: int = 0) -> None:
    print(f"{'  ' * indent}{msg}", flush=True)


def decade_index(date) -> int:
    """Map a date to its decade-of-month index (0, 1 or 2).

    Uzbek water accounting uses dekada: days 1-10, 11-20, 21-end of month.
    The third decade is 8-11 days long; that irregularity is real and we keep
    it rather than forcing uniform 10-day bins.
    """
    return min((date.day - 1) // 10, 2)


def season_decades(start, end):
    """Yield (label, first_day, last_day) for every decade in the season."""
    import calendar
    from datetime import date as _date

    out = []
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        ndays = calendar.monthrange(y, m)[1]
        for d in range(3):
            lo = d * 10 + 1
            hi = ndays if d == 2 else (d + 1) * 10
            first, last = _date(y, m, lo), _date(y, m, hi)
            if last >= start and first <= end:
                out.append((f"{y}-{m:02d}-D{d + 1}", first, last))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def http_get(url: str, dest: Path, headers: dict | None = None,
             desc: str | None = None) -> Path:
    """Download to dest with resumable caching. Returns dest."""
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    last = None
    for attempt in range(_RETRIES):
        try:
            with requests.get(url, headers=headers or {}, stream=True,
                              timeout=300) as r:
                r.raise_for_status()
                with open(tmp, "wb") as fh:
                    for chunk in r.iter_content(1 << 20):
                        fh.write(chunk)
            tmp.replace(dest)
            return dest
        except Exception as e:  # noqa: BLE001 - report and retry
            last = e
            log(f"[retry {attempt + 1}/{_RETRIES}] {desc or url}: {e}", 2)
            time.sleep(_BACKOFF_S)
    tmp.unlink(missing_ok=True)
    raise RuntimeError(f"failed to download {desc or url}: {last}")


def overpass(query: str, dest: Path, cfg: dict) -> dict:
    """Run an Overpass query with endpoint failover and disk cache.

    Overpass returns HTTP 429 without a descriptive User-Agent, and region-wide
    area lookups by ISO code time out -- resolve relation ids first and query
    area(36<relid>) instead.
    """
    if dest.exists() and dest.stat().st_size > 0:
        return json.loads(dest.read_text())
    dest.parent.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": cfg["osm"]["user_agent"]}
    last = None
    for attempt in range(_RETRIES):
        for ep in cfg["osm"]["overpass_endpoints"]:
            host = ep.split("/")[2]
            try:
                r = requests.post(ep, data={"data": query}, headers=headers,
                                  timeout=600)
                if r.status_code == 200 and r.text.lstrip().startswith("{"):
                    dest.write_text(r.text)
                    log(f"{dest.name} <- {host} ({len(r.text) / 1e6:.1f} MB)", 2)
                    return json.loads(r.text)
                last = f"{host} HTTP {r.status_code}"
            except Exception as e:  # noqa: BLE001
                last = f"{host} {type(e).__name__}: {e}"
            log(f"[retry] {dest.name}: {last}", 2)
            time.sleep(_BACKOFF_S)
    raise RuntimeError(f"overpass failed for {dest.name}: {last}")


def node_key(v) -> tuple:
    """Coerce a graph node back to a hashable tuple.

    Graph nodes are (x, y) tuples, but a column of them written to Parquet
    comes back as numpy arrays, which are unhashable. Passing one to networkx
    does NOT raise a type error -- `__contains__` swallows the TypeError and
    returns False, so networkx raises NodeNotFound instead and any handler for
    that quietly produces an empty path. That silently removed every canal
    capacity constraint from the optimizer once already. Always route node
    lookups through here.
    """
    return tuple(float(x) for x in v)


def die(msg: str) -> None:
    log(f"\nERROR: {msg}")
    sys.exit(1)
