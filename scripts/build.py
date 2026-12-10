"""Build the map data from the raw JAO files and the OpenStreetMap substations.

Outputs (docs/data/):
  meta.json                 days, zones, update time
  elements.json             one entry per network element (TSO + CNE name) with its location
  cnecs.json                one entry per CNEC (element + contingency + direction)
  mtu/YYYY-MM.json          per MTU: relative zone prices and the active CNECs with their values
  daily.json                per day and CNEC: active hours, shadow price and spread sums (for statistics)
and data/substation_matching.csv, a report of how every element was located (to fix by hand if needed).
"""
from __future__ import annotations

import csv
import gzip
import json
import re
import sys
from collections import defaultdict, deque
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from substation_match import TSO_COUNTRY, Matcher, locate_cne  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
OUT = ROOT / "docs" / "data"
TZ = "Europe/Amsterdam"
CORE = ["AT", "BE", "CZ", "DE", "FR", "HR", "HU", "NL", "PL", "RO", "SI", "SK"]
ZONE_OF_COUNTRY = {"DE": "DE_LU", "LU": "DE_LU"}
TSO_NAMES = {**TSO_COUNTRY, "SWISSGRID": "CH"}


def tso_key(t) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(t or "").upper())


def base_zone(h) -> str | None:
    """'DE_via_HVDC' -> 'DE', 'NL_NO2_NorNed' -> 'NL', 'BE_AL_HVDC' -> 'BE', 'CH' -> None (not Core)."""
    h = str(h or "")
    z = h.split("_")[0].upper()
    return z if z in CORE else None


def load(dataset: str) -> pd.DataFrame:
    files = sorted((RAW / dataset).glob("*.csv.gz"))
    if not files:
        return pd.DataFrame()
    df = pd.concat([pd.read_csv(f, low_memory=False) for f in files], ignore_index=True)
    df["dateTimeUtc"] = pd.to_datetime(df["dateTimeUtc"], utc=True)
    return df


# ---------------------------------------------------------------- prices
def relative_prices(spread: pd.DataFrame) -> pd.DataFrame:
    """Zone prices relative to the Core average, rebuilt from border spreads (border_A_B = price B - price A)."""
    edges = []
    for col in spread.columns:
        m = re.fullmatch(r"border_([A-Z0-9]+)_([A-Z0-9]+)", col)
        if m and m.group(1) in CORE and m.group(2) in CORE:
            edges.append((m.group(1), m.group(2), col))
    adj = defaultdict(list)
    for a, b, col in edges:
        adj[a].append((b, col, +1))
        adj[b].append((a, col, -1))
    sp = spread.set_index("dateTimeUtc").sort_index()
    sp = sp[~sp.index.duplicated(keep="last")]
    prices = pd.DataFrame(index=sp.index, columns=CORE, dtype=float)
    prices["DE"] = 0.0
    seen, q = {"DE"}, deque(["DE"])
    while q:
        a = q.popleft()
        for b, col, sign in adj[a]:
            if b in seen:
                continue
            prices[b] = prices[a] + sign * pd.to_numeric(sp[col], errors="coerce")
            seen.add(b); q.append(b)
    return prices.sub(prices.mean(axis=1), axis=0).round(2)


def absolute_prices(rel: pd.DataFrame) -> pd.DataFrame | None:
    """Absolute zone prices: DE-LU day-ahead price (SMARD via Energy-Charts) + JAO spread of each zone to DE."""
    files = sorted((RAW / "price_delu").glob("*.csv.gz"))
    if not files or rel.empty:
        return None
    de = pd.concat([pd.read_csv(f) for f in files])
    de["dateTimeUtc"] = pd.to_datetime(de["dateTimeUtc"], utc=True)
    de = de.drop_duplicates("dateTimeUtc").set_index("dateTimeUtc")["price"].sort_index()
    de = de.reindex(rel.index, method="ffill", tolerance=pd.Timedelta("59min"))
    out = rel.sub(rel["DE"], axis=0).add(de, axis=0).round(2)
    print(f"absolute prices for {out['DE'].notna().mean():.1%} of MTUs")
    return out


def mtu_hours(index: pd.DatetimeIndex) -> pd.Series:
    t = pd.Series(index, index=index)
    step = (t.shift(-1) - t).dt.total_seconds() / 3600
    step = step.where(step.isin([0.25, 0.5, 1.0]))
    return step.bfill().ffill().fillna(1.0)


# ---------------------------------------------------------------- locations
def zone_points() -> dict:
    gj = json.loads((OUT / "core_zones.geojson").read_text())
    pts = {f["properties"]["zone"]: f["properties"]["label"] for f in gj["features"]}
    pts["CH"] = [46.8, 8.2]
    return pts


# External constraints and HVDC virtual hubs, placed at the link's converter station in Core
VIRTUAL_SITES = [
    (r"_AL_|\bAL_|ALEGRO", None),                         # ALEGrO: BE-DE border anchor
    (r"COBRA", [53.437, 6.862]),                          # COBRAcable, Eemshaven
    (r"NORNED", [53.434, 6.866]),                         # NorNed, Eemshaven
    (r"NO2_BIGHUB|NORDLINK", [53.920, 9.376]),            # NordLink, Wilster
    (r"SE4_BALTIC|BALTIC", [53.895, 10.799]),             # Baltic Cable, Lübeck-Herrenwyk
    (r"DK2|KONTEK|KRIEGERS", [54.093, 12.207]),           # Kontek / Kriegers Flak, Bentwisch
    (r"DK1", [54.790, 9.340]),                            # DE-DK1 border
    (r"SE4_SWEPOL|SWEPOL", [54.502, 16.885]),             # SwePol, Słupsk
    (r"LT_BIGHUB|LITPOL", [53.818, 22.370]),              # LitPol, Ełk
    (r"RO_BG", [43.700, 24.900]),                         # RO-BG border
]


def virtual_location(name: str, zp: dict, anchors: dict):
    if not re.search(r"external constraint|^[A-Z]{2}_[A-Z0-9_]+_(import|export)$|_AL_|_VH|BIGHUB", name, re.I):
        return None
    up = name.upper()
    for pat, pt in VIRTUAL_SITES:
        if re.search(pat, up):
            if pt is None:
                a = anchors.get("BE>DE_LU")
                return a["pt"] if a else zp.get("BE")
            return pt
    m = re.search(r"\b([A-Z]{2})_", up)                  # e.g. "External Constraint PL_export"
    z = ZONE_OF_COUNTRY.get(m.group(1), m.group(1)) if m else None
    return zp.get(z) if z in zp else zp.get("BE")


def locate(elements: pd.DataFrame, matcher: Matcher | None) -> list[dict]:
    zp = zone_points()
    anchors = json.loads((OUT / "border_anchors.json").read_text())
    out, report = [], []
    for i, e in enumerate(elements.itertuples(index=False)):
        country = TSO_NAMES.get(tso_key(e.tso))
        zone = ZONE_OF_COUNTRY.get(country, country) or "?"
        name = str(e.cnecName)
        geo, how, subs = None, "zone", []
        virt = virtual_location(name, zp, anchors)
        if virt:
            geo, how = [virt], "virtual"
        elif matcher:
            pts = []
            for part, m in locate_cne(name, country, tso_key(e.tso), matcher):
                subs.append({"jao": part, "osm": m["name"] if m else None, "score": m.get("score") if m else None})
                if m:
                    pts.append([m["lat"], m["lon"]])
            if pts:
                # two substations that are absurdly far apart are almost certainly a wrong match
                if len(pts) == 2 and abs(pts[0][0] - pts[1][0]) + abs(pts[0][1] - pts[1][1]) > 4:
                    pts = pts[:1]
                geo, how = pts, "osm"
        if geo is None:
            geo, how = [zp.get(zone, [50.5, 10.5])], "zone"
        out.append({"id": i, "tso": str(e.tso), "zone": zone, "name": name, "geo": geo, "loc": how})
        report.append({"tso": e.tso, "zone": zone, "cnecName": name, "located": how,
                       "substations": "; ".join(f"{s['jao']} -> {s['osm'] or '?'}" + (f" ({s['score']})" if s["score"] else "") for s in subs),
                       "coordinates": " | ".join(f"{p[0]:.4f},{p[1]:.4f}" for p in geo if p)})
    with open(ROOT / "data" / "substation_matching.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(report[0]) if report else ["tso"])
        w.writeheader(); w.writerows(report)
    return out


# ---------------------------------------------------------------- main
def main() -> None:
    act = load("active")
    if act.empty:
        raise SystemExit("no active constraint data yet")
    spread = load("spread")
    prices = relative_prices(spread) if not spread.empty else pd.DataFrame(columns=CORE)
    absolute = absolute_prices(prices)

    act["tso"] = act["tso"].fillna("").astype(str)
    act["cnecName"] = act["cnecName"].fillna("").astype(str).str.strip()
    act["contName"] = act["contName"].fillna("BASECASE").astype(str).str.strip().replace({"": "BASECASE"})
    act["direction"] = act["direction"].fillna("").astype(str)

    # elements and CNECs
    elements = act[["tso", "cnecName"]].drop_duplicates().sort_values(["tso", "cnecName"]).reset_index(drop=True)
    osm_file = ROOT / "data" / "osm_substations.json.gz"
    matcher = None
    if osm_file.exists():
        with gzip.open(osm_file, "rt", encoding="utf-8") as f:
            matcher = Matcher(json.load(f), ROOT / "data" / "substation_overrides.csv")
    el_list = locate(elements, matcher)
    el_id = {(e["tso"], e["name"]): e["id"] for e in el_list}
    act["el"] = [el_id[(t, n)] for t, n in zip(act["tso"], act["cnecName"])]
    cnecs = act[["el", "contName", "direction"]].drop_duplicates().sort_values(["el", "contName", "direction"]).reset_index(drop=True)
    cnec_id = {(r.el, r.contName, r.direction): i for i, r in enumerate(cnecs.itertuples(index=False))}
    act["cnec"] = [cnec_id[k] for k in zip(act["el"], act["contName"], act["direction"])]

    # prices and spreads for every occurrence
    all_t = act["dateTimeUtc"].drop_duplicates().sort_values()
    idx = pd.DatetimeIndex(sorted(set(all_t) | set(prices.index)))
    hours = mtu_hours(idx)
    act["h"] = hours.reindex(act["dateTimeUtc"]).values
    P = prices.reindex(idx)
    zone_codes = sorted(set(act["hubFrom"].fillna("").astype(str)) | set(act["hubTo"].fillna("").astype(str)))
    zc = {z: i for i, z in enumerate(zone_codes)}

    def pair_spread(row_t, hf, ht):
        a, b = base_zone(hf), base_zone(ht)
        if a is None or b is None or a == b or row_t not in P.index:
            return np.nan
        return P.at[row_t, b] - P.at[row_t, a]
    act["spread"] = [pair_spread(t, a, b) for t, a, b in zip(act["dateTimeUtc"], act["hubFrom"], act["hubTo"])]
    core_spread = (P.max(axis=1) - P.min(axis=1)).round(2)
    act["coreSpread"] = core_spread.reindex(act["dateTimeUtc"]).values

    # ---- per-month MTU files
    (OUT / "mtu").mkdir(parents=True, exist_ok=True)
    act["month"] = act["dateTimeUtc"].dt.tz_convert(TZ).dt.strftime("%Y-%m")
    months = sorted(act["month"].unique())
    keep_files = set()
    for month in months:
        part = act[act["month"] == month].sort_values(["dateTimeUtc", "shadowPrice"], ascending=[True, False])
        ts = sorted(part["dateTimeUtc"].unique())
        rows = []
        for t, g in part.groupby("dateTimeUtc", sort=True):
            rows.append([[int(r.cnec), round(float(r.shadowPrice), 2), _int(r.ram), _int(r.fmax), _r(r.maxZ2ZPtdf, 4),
                          zc.get(str(r.hubFrom) if pd.notna(r.hubFrom) else "", None), zc.get(str(r.hubTo) if pd.notna(r.hubTo) else "", None),
                          _r(r.spread, 2), _int(r.f0core), _int(r.frm), _int(r.amr), _r(r.minRamFactor, 1)]
                         for r in g.itertuples(index=False)])
        pr = P.reindex(pd.DatetimeIndex(ts))
        pa = absolute.reindex(pd.DatetimeIndex(ts)) if absolute is not None else None
        payload = {
            "t": [pd.Timestamp(t).strftime("%Y-%m-%dT%H:%MZ") for t in ts],
            "h": [float(hours.get(t, 1.0)) for t in ts],
            "p": [[None if pd.isna(v) else float(v) for v in row] for row in pr[CORE].values],
            "cs": [None if pd.isna(v) else float(v) for v in core_spread.reindex(pd.DatetimeIndex(ts)).values],
            "pa": ([[None if pd.isna(v) else round(float(v), 2) for v in row] for row in pa[CORE].values]
                   if pa is not None else None),
            "a": rows,
        }
        f = OUT / "mtu" / f"{month}.json"
        f.write_text(json.dumps(payload, separators=(",", ":")))
        keep_files.add(f.name)
    for f in (OUT / "mtu").glob("*.json"):
        if f.name not in keep_files:
            f.unlink()

    # ---- daily aggregates per CNEC
    act["day"] = act["dateTimeUtc"].dt.tz_convert(TZ).dt.strftime("%Y-%m-%d")
    act["spH"] = act["shadowPrice"] * act["h"]
    act["sprH"] = act["spread"] * act["h"]
    act["sprHn"] = np.where(act["spread"].notna(), act["h"], 0.0)
    act["csH"] = act["coreSpread"] * act["h"]
    g = act.groupby(["day", "cnec"]).agg(h=("h", "sum"), sp=("spH", "sum"), mx=("shadowPrice", "max"),
                                          spr=("sprH", "sum"), sprn=("sprHn", "sum"), cs=("csH", "sum")).reset_index()
    days = sorted(act["day"].unique())
    day_ix = {d: i for i, d in enumerate(days)}
    per_day = [[] for _ in days]
    for r in g.itertuples(index=False):
        per_day[day_ix[r.day]].append([int(r.cnec), round(r.h, 2), round(r.sp, 1), round(r.mx, 2),
                                       round(r.spr, 1) if pd.notna(r.spr) else 0, round(r.sprn, 2), round(r.cs, 1) if pd.notna(r.cs) else 0])
    # hours with results per day (denominator for "share of time")
    dh = hours.groupby(idx.tz_convert(TZ).strftime("%Y-%m-%d")).sum()
    (OUT / "daily.json").write_text(json.dumps({"days": days, "dayHours": [round(float(dh.get(d, 24)), 2) for d in days],
                                                "rows": per_day}, separators=(",", ":")))

    # ---- elements, CNECs, meta
    (OUT / "elements.json").write_text(json.dumps(el_list, separators=(",", ":"), ensure_ascii=False))
    (OUT / "cnecs.json").write_text(json.dumps([[int(r.el), r.contName, r.direction] for r in cnecs.itertuples(index=False)],
                                               separators=(",", ":"), ensure_ascii=False))
    located = defaultdict(int)
    for e in el_list:
        located[e["loc"]] += 1
    meta = {"generated": pd.Timestamp.now(tz="UTC").strftime("%Y-%m-%dT%H:%MZ"), "days": [days[0], days[-1]],
            "months": months, "zones": CORE, "hubCodes": zone_codes, "lastMtu": act["dateTimeUtc"].max().strftime("%Y-%m-%dT%H:%MZ"),
            "elements": len(el_list), "cnecs": len(cnecs), "located": dict(located)}
    (OUT / "meta.json").write_text(json.dumps(meta, separators=(",", ":")))
    size = sum(f.stat().st_size for f in OUT.rglob("*.json")) / 1e6
    print(f"{len(act)} active-constraint rows, {len(el_list)} elements ({dict(located)}), {len(cnecs)} CNECs, "
          f"{len(days)} days, {len(months)} month files, {size:.1f} MB of JSON")


def _int(v):
    return None if v is None or pd.isna(v) else int(round(float(v)))


def _r(v, n):
    return None if v is None or pd.isna(v) else round(float(v), n)


if __name__ == "__main__":
    main()
