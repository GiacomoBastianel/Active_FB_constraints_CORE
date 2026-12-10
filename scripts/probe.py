"""One-off probe: print the structure of JAO active constraints / price spreads and test Overpass."""
import json, time
import pandas as pd, requests
from jao import JaoPublicationToolClient

c = JaoPublicationToolClient()
for day in ["2022-06-15", "2026-12-08"]:
    d = pd.Timestamp(day, tz="Europe/Amsterdam")
    for name, fn in [("shadowPrices", lambda: c.query_active_constraints(d)),
                     ("priceSpread", lambda: c.query_price_spread(d, d + pd.Timedelta(hours=23)))]:
        try:
            recs = fn()
        except Exception as e:
            print(f"### {name} {day}: ERROR {e!r}"); continue
        print(f"### {name} {day}: {len(recs)} records")
        if recs:
            print("KEYS:", list(recs[0].keys()))
            for r in recs[:3]:
                print(json.dumps({k: v for k, v in r.items() if not str(k).lower().startswith("ptdf")}, default=str)[:1500])
            if name == "shadowPrices":
                df = pd.DataFrame(recs)
                print("per-MTU counts:", df.groupby("dateTimeUtc").size().describe().to_dict())
                for col in ["tso", "hubFrom", "hubTo", "substationFrom", "substationTo", "cneName", "contName", "direction"]:
                    if col in df:
                        print(f"  {col}: {df[col].astype(str).unique()[:25].tolist()}")

q = """[out:json][timeout:300];
(
  node["power"="substation"]["name"](44.0,-5.5,55.5,30.0);
  way["power"="substation"]["name"](44.0,-5.5,55.5,30.0);
  relation["power"="substation"]["name"](44.0,-5.5,55.5,30.0);
);
out center tags;"""
t0 = time.time()
for url in ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]:
    try:
        r = requests.post(url, data={"data": q}, timeout=400)
        print(f"### overpass {url}: HTTP {r.status_code}, {len(r.content)/1e6:.1f} MB, {time.time()-t0:.0f}s")
        if r.ok:
            el = r.json()["elements"]
            print("elements:", len(el))
            hv = [e for e in el if any(v.isdigit() and int(v) >= 110000 for v in str(e.get("tags", {}).get("voltage", "")).split(";"))]
            print("with voltage >= 110 kV:", len(hv))
            for e in hv[:15]:
                print(json.dumps({"name": e["tags"].get("name"), "voltage": e["tags"].get("voltage"),
                                  "operator": e["tags"].get("operator"), "lat": e.get("lat") or e.get("center", {}).get("lat"),
                                  "lon": e.get("lon") or e.get("center", {}).get("lon")}, ensure_ascii=False))
            break
    except Exception as e:
        print(f"### overpass {url}: ERROR {e!r}")
