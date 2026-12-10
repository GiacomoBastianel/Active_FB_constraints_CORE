"""Download the DE-LU day-ahead price (Energy-Charts / Bundesnetzagentur | SMARD.de, CC BY 4.0).

Only DE-LU is fetched: every other Core zone's price follows exactly from it and JAO's price spreads,
and DE-LU is published under CC BY 4.0. Stored in data/raw/price_delu/YYYY-MM.csv.gz.
The API allows about 2 requests per minute, so requests are spaced out (one month per request).
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "price_delu"
TZ = "Europe/Berlin"
GO_LIVE = pd.Timestamp("2022-06-01", tz=TZ)
UA = {"User-Agent": "Active_FB_constraints_CORE (github.com/GiacomoBastianel)"}


def get(url: str, params: dict) -> dict | None:
    for attempt in range(6):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=120)
            if r.status_code == 429:
                wait = int(r.headers.get("Retry-After", "40")) + 2
                print(f"  rate limited, waiting {wait}s", flush=True)
                time.sleep(wait)
                continue
            if r.ok:
                return r.json()
            print(f"  {url} {params}: HTTP {r.status_code} {r.text[:200]!r}", flush=True)
            if r.status_code in (400, 404):
                return None
        except Exception as exc:
            print(f"  {url}: {exc!r}", flush=True)
        time.sleep(40)
    return None


def parse(js: dict) -> pd.DataFrame:
    """Accepts both the v2 envelope (data: [{timestamp, values: {id: v}}]) and v1 (unix_seconds, price)."""
    if "data" in js and isinstance(js["data"], list):
        rows = []
        for d in js["data"]:
            vals = d.get("values") or {}
            key = next((k for k in vals if "price" in k.lower() or "day_ahead" in k.lower()), next(iter(vals), None))
            rows.append((d.get("timestamp"), vals.get(key) if key else None))
        df = pd.DataFrame(rows, columns=["t", "price"])
        df["t"] = pd.to_datetime(df["t"], utc=True)
    elif "unix_seconds" in js:
        df = pd.DataFrame({"t": pd.to_datetime(js["unix_seconds"], unit="s", utc=True), "price": js.get("price")})
    else:
        return pd.DataFrame(columns=["dateTimeUtc", "price"])
    df = df.dropna(subset=["price"])
    return pd.DataFrame({"dateTimeUtc": df["t"], "price": pd.to_numeric(df["price"], errors="coerce").round(2)})


def save(df: pd.DataFrame) -> None:
    if df.empty:
        return
    df["_m"] = df["dateTimeUtc"].dt.tz_convert("Europe/Amsterdam").dt.strftime("%Y-%m")
    for month, part in df.groupby("_m"):
        path = RAW / f"{month}.csv.gz"
        part = part.drop(columns="_m")
        if path.exists():
            old = pd.read_csv(path)
            old["dateTimeUtc"] = pd.to_datetime(old["dateTimeUtc"], utc=True)
            part = pd.concat([old, part])
        part = part.drop_duplicates("dateTimeUtc", keep="last").sort_values("dateTimeUtc")
        part["dateTimeUtc"] = part["dateTimeUtc"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        RAW.mkdir(parents=True, exist_ok=True)
        part.to_csv(path, index=False, compression="gzip")


def main() -> int:
    files = sorted(RAW.glob("*.csv.gz"))
    if files:
        last = pd.to_datetime(pd.read_csv(files[-1])["dateTimeUtc"], utc=True).max().tz_convert(TZ)
        start = (last - pd.Timedelta(days=3)).normalize()
    else:
        start = GO_LIVE
    end = pd.Timestamp.now(tz=TZ).normalize() + pd.Timedelta(days=1)
    print(f"DE-LU prices: {start:%Y-%m-%d} -> {end:%Y-%m-%d}", flush=True)
    cur, first = start, True
    while cur <= end:
        to = min(end, (cur + pd.offsets.MonthEnd(0)).normalize())
        if not first:
            time.sleep(32)                      # stay under ~2 requests per minute
        first = False
        params = {"bzn": "DE-LU", "start": cur.strftime("%Y-%m-%d"), "end": to.strftime("%Y-%m-%d")}
        js = get("https://api.energy-charts.info/v2/price", params)
        if js is None:
            js = get("https://api.energy-charts.info/price", params)   # older v1 format
        if js is None:
            print("  giving up for now; the next run continues"); break
        df = parse(js)
        lic = js.get("license") or js.get("license_info")
        print(f"  {params['start']}..{params['end']}: {len(df)} values; license: {lic}", flush=True)
        save(df)
        cur = to + pd.Timedelta(days=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
