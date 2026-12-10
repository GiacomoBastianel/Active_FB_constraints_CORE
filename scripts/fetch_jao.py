"""Incrementally download Core active flow-based constraints and price spreads from JAO.

    data/raw/active/YYYY-MM.csv.gz   one row per active CNEC and MTU (shadow price, RAM, components, Core PTDFs)
    data/raw/spread/YYYY-MM.csv.gz   price spread per Core border and MTU (border_A_B = price B - price A)

Usage:
    python scripts/fetch_jao.py                      # continue from the last stored day
    python scripts/fetch_jao.py --start 2024-01-01 --end 2024-01-31
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import pandas as pd
from jao import JaoPublicationToolClient
from jao.exceptions import NoMatchingDataError

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
TZ = "Europe/Amsterdam"
GO_LIVE = pd.Timestamp("2022-06-09", tz=TZ)
OVERLAP_DAYS = 3
CORE_HUBS = ["AT", "BE", "CZ", "DE", "FR", "HR", "HU", "NL", "PL", "RO", "SI", "SK", "ALBE", "ALDE"]
ACTIVE_COLS = ["dateTimeUtc", "tso", "cnecName", "cnecEic", "contName", "branchEic", "direction", "shadowPrice",
               "ram", "fmax", "imax", "frm", "fref", "f0core", "f0all", "fuaf", "amr", "ltaMargin", "cva", "iva",
               "minRamFactor", "maxZ2ZPtdf", "hubFrom", "hubTo"]


def last_day(dataset: str) -> pd.Timestamp | None:
    files = sorted((RAW / dataset).glob("*.csv.gz"))
    if not files:
        return None
    df = pd.read_csv(files[-1], usecols=["dateTimeUtc"])
    return None if df.empty else pd.to_datetime(df["dateTimeUtc"], utc=True).max().tz_convert(TZ).normalize()


def save(dataset: str, df: pd.DataFrame, key: list[str]) -> int:
    if df.empty:
        return 0
    df = df.copy()
    df["dateTimeUtc"] = pd.to_datetime(df["dateTimeUtc"], utc=True)
    df["_m"] = df["dateTimeUtc"].dt.tz_convert(TZ).dt.strftime("%Y-%m")
    for month, part in df.groupby("_m"):
        part = part.drop(columns="_m")
        path = RAW / dataset / f"{month}.csv.gz"
        if path.exists():
            old = pd.read_csv(path)
            old["dateTimeUtc"] = pd.to_datetime(old["dateTimeUtc"], utc=True)
            # replace whole MTUs that were downloaded again
            old = old[~old["dateTimeUtc"].isin(part["dateTimeUtc"].unique())]
            part = pd.concat([old, part], ignore_index=True)
        part = part.drop_duplicates(key, keep="last").sort_values(key)
        part["dateTimeUtc"] = part["dateTimeUtc"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        path.parent.mkdir(parents=True, exist_ok=True)
        part.to_csv(path, index=False, compression="gzip")
    return len(df)


def retry(fn, what: str):
    for attempt in range(5):
        try:
            return fn()
        except NoMatchingDataError:
            return []
        except Exception as exc:
            wait = 30 * (attempt + 1)
            print(f"  {what}: {exc!r}, retrying in {wait}s", flush=True)
            time.sleep(wait)
    print(f"  {what}: giving up for now")
    return None


def active_frame(recs: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(recs)
    if df.empty:
        return df
    for c in ACTIVE_COLS:
        if c not in df:
            df[c] = None
    out = df[ACTIVE_COLS].copy()
    for h in CORE_HUBS:
        out[f"ptdf_{h}"] = pd.to_numeric(df.get(f"hub_{h}"), errors="coerce").round(5)
    for c in ("cnecName", "contName", "tso"):
        out[c] = out[c].astype("string").str.strip()
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start"); ap.add_argument("--end")
    ap.add_argument("--time-budget", type=float, default=300, help="minutes")
    args = ap.parse_args()
    t0 = time.time()
    c = JaoPublicationToolClient()
    today = pd.Timestamp.now(tz=TZ).normalize()
    end = pd.Timestamp(args.end, tz=TZ) if args.end else today + pd.Timedelta(days=1)

    # active constraints: one request per delivery day
    last = last_day("active")
    start = pd.Timestamp(args.start, tz=TZ) if args.start else (
        GO_LIVE if last is None else max(GO_LIVE, last - pd.Timedelta(days=OVERLAP_DAYS)))
    print(f"active constraints: {start:%Y-%m-%d} -> {end:%Y-%m-%d}", flush=True)
    buf, day = [], start
    while day <= end:
        if (time.time() - t0) / 60 > args.time_budget:
            print("time budget reached"); break
        recs = retry(lambda: c.query_active_constraints(day), f"active {day:%Y-%m-%d}")
        if recs is None:
            break
        if recs:
            buf.append(active_frame(recs))
        if day.day == 1 or day >= end or len(buf) >= 15:
            n = save("active", pd.concat(buf, ignore_index=True), ["dateTimeUtc", "tso", "cnecName", "contName", "direction"]) if buf else 0
            print(f"  ..{day:%Y-%m-%d}: saved {n} rows", flush=True)
            buf = []
        day += pd.Timedelta(days=1)
    if buf:
        save("active", pd.concat(buf, ignore_index=True), ["dateTimeUtc", "tso", "cnecName", "contName", "direction"])

    # price spreads: two weeks per request
    last = last_day("spread")
    start = pd.Timestamp(args.start, tz=TZ) if args.start else (
        GO_LIVE if last is None else max(GO_LIVE, last - pd.Timedelta(days=OVERLAP_DAYS)))
    print(f"price spreads: {start:%Y-%m-%d} -> {end:%Y-%m-%d}", flush=True)
    cur = start
    while cur <= end:
        if (time.time() - t0) / 60 > args.time_budget:
            print("time budget reached"); break
        to = min(end, cur + pd.Timedelta(days=13)).replace(hour=23, minute=59)
        recs = retry(lambda: c.query_price_spread(cur, to), f"spread {cur:%Y-%m-%d}")
        if recs is None:
            break
        n = save("spread", pd.DataFrame(recs).drop(columns=["id"], errors="ignore"), ["dateTimeUtc"]) if recs else 0
        print(f"  {cur:%Y-%m-%d}..{to:%Y-%m-%d}: {n} rows", flush=True)
        cur = (to + pd.Timedelta(minutes=1)).normalize()
    return 0


if __name__ == "__main__":
    sys.exit(main())
