"""Download named high-voltage substations (and power plants, where some CNECs end) from OpenStreetMap.

Writes data/osm_substations.json.gz: [{name, names, voltage, operator, lat, lon, country, kind}].
Run rarely (monthly is plenty); the matching step reads this file.
"""
from __future__ import annotations

import gzip
import json
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "osm_substations.json.gz"
SERVERS = ["https://overpass-api.de/api/interpreter",
           "https://overpass.kumi.systems/api/interpreter",
           "https://overpass.private.coffee/api/interpreter"]
# Core countries plus neighbours where some CNECs end
COUNTRIES_ISO = ["DE", "NL", "BE", "LU", "FR", "AT", "CZ", "SK", "HU", "PL", "SI", "HR", "RO", "CH", "RS", "IT", "DK",
                 "BA", "MD", "UA"]
QUERY = """[out:json][timeout:600];
area["ISO3166-1"="{iso}"][admin_level=2]->.a;
(
  nwr["power"="substation"]["name"](area.a);
  nwr["power"="plant"]["name"]["plant:source"~"nuclear|coal|gas|lignite|hydro|oil|biomass"](area.a);
);
out center tags;"""
NAME_TAGS = ("name", "alt_name", "old_name", "official_name", "short_name", "name:de", "name:fr", "name:en",
             "name:hu", "name:cs", "name:sk", "name:pl", "name:sl", "name:hr", "name:ro", "name:nl", "name:sr-Latn",
             "name:bs", "name:uk", "name:ru", "int_name", "loc_name", "ref")


def max_voltage(v: str | None) -> int:
    best = 0
    for part in str(v or "").replace(",", ";").split(";"):
        part = part.strip()
        if part.isdigit():
            best = max(best, int(part))
    return best


def overpass(iso: str) -> list[dict] | None:
    for attempt in range(3):
        for url in SERVERS:
            try:
                t0 = time.time()
                r = requests.post(url, data={"data": QUERY.format(iso=iso)}, timeout=700,
                                  headers={"User-Agent": "Active_FB_constraints_CORE (github.com/GiacomoBastianel)"})
                js = r.json() if r.ok and r.headers.get("content-type", "").startswith("application/json") else None
                if js is not None and "elements" in js and not js.get("remark", "").lower().startswith("runtime error"):
                    print(f"  {iso}: {len(js['elements'])} elements from {url} in {time.time()-t0:.0f}s", flush=True)
                    return js["elements"]
                print(f"  {iso}: {url} HTTP {r.status_code} {(js or {}).get('remark', r.text[:200])!r}", flush=True)
            except Exception as exc:
                print(f"  {iso}: {url} {exc!r}", flush=True)
            time.sleep(20)
        time.sleep(60 * (attempt + 1))
    return None


def main() -> int:
    previous = []
    if OUT.exists():
        with gzip.open(OUT, "rt", encoding="utf-8") as f:
            previous = json.load(f)
    out, seen = [], set()
    for iso in COUNTRIES_ISO:
        elements = overpass(iso)
        if elements is None:   # keep what we had for this country
            print(f"  {iso}: keeping previous data")
            out += [s for s in previous if s["country"] == iso]
            continue
        for el in elements:
            tags = el.get("tags", {})
            lat = el.get("lat") or el.get("center", {}).get("lat")
            lon = el.get("lon") or el.get("center", {}).get("lon")
            key = (el["type"], el["id"])
            if lat is None or key in seen:
                continue
            seen.add(key)
            names = sorted({tags[k] for k in NAME_TAGS if tags.get(k)})
            if not names:
                continue
            out.append({
                "name": tags.get("name") or names[0], "names": names,
                "voltage": max_voltage(tags.get("voltage")), "operator": tags.get("operator", ""),
                "lat": round(lat, 5), "lon": round(lon, 5), "country": iso,
                "kind": "plant" if tags.get("power") == "plant" else "substation",
                "osm": f"{el['type'][0]}{el['id']}",
            })
        time.sleep(10)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(OUT, "wt", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"wrote {OUT.relative_to(ROOT)}: {len(out)} named substations/plants, "
          f"{sum(1 for s in out if s['voltage'] >= 110000)} at 110 kV or more")
    return 0


if __name__ == "__main__":
    sys.exit(main())
