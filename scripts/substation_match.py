"""Match JAO substation names to OpenStreetMap substations.

JAO writes names in ASCII and often abbreviated ("Duernrohr", "R.Sobota", "St-Vulbas"); OSM uses the local
spelling, often with a prefix ("Umspannwerk Dürnrohr", "Rozvodňa Rimavská Sobota", "Poste de Saint-Vulbas").
Both sides are normalised to plain lowercase tokens without such prefixes, then scored token by token.
Candidates in the TSO's country, at high voltage and run by that TSO are preferred.

Manual fixes go in data/substation_overrides.csv (country, jao_name, lat, lon) and always win.
"""
from __future__ import annotations

import csv
import difflib
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

TSO_COUNTRY = {
    "50HERTZ": "DE", "AMPRION": "DE", "TENNETGMBH": "DE", "TENNET GMBH": "DE", "TENNETDE": "DE", "TRANSNETBW": "DE",
    "TENNETBV": "NL", "TENNET BV": "NL", "TENNETNL": "NL", "ELIA": "BE", "RTE": "FR", "APG": "AT", "CEPS": "CZ",
    "SEPS": "SK", "MAVIR": "HU", "PSE": "PL", "ELES": "SI", "HOPS": "HR", "TRANSELECTRICA": "RO", "CREOS": "LU",
}
TSO_OPERATOR = {  # substring expected in the OSM operator tag
    "50HERTZ": "50hertz", "AMPRION": "amprion", "TENNETGMBH": "tennet", "TENNETBV": "tennet", "TRANSNETBW": "transnet",
    "ELIA": "elia", "RTE": "rte", "APG": "apg", "CEPS": "ceps", "SEPS": "seps", "MAVIR": "mavir", "PSE": "pse",
    "ELES": "eles", "HOPS": "hops", "TRANSELECTRICA": "transelectrica", "CREOS": "creos",
}
ZONE_COUNTRY = {"DE_LU": "DE", "DE": "DE", "ALBE": "BE", "ALDE": "DE"}

STOP = set("""
umspannwerk uw unterwerk schaltanlage schaltwerk schaltstation umspannanlage station substation sub ss
poste source postes electrique transformateur
transformovna tr rozvodna rozvodnica rozvodne trafostanica elektricka stanica elektrarna
gpz stacja rozdzielnia elektroenergetyczna sieciowa elektrownia
alallomas allomas eromu
razdelilna transformatorska postaja rtp tp tst
statia statie electrica de transformare
kraftwerk kw kraftwerke power plant centrale nucleaire cnpe
kv kva hs vvn vn zvn
de la le les du des van der den het am an im
""".split())


def strip_accents(s: str) -> str:
    s = s.replace("ß", "ss").replace("ł", "l").replace("Ł", "L").replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFKD", s)
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def tokens(name: str) -> list[str]:
    s = strip_accents(str(name)).lower()
    s = s.replace("ae", "a").replace("oe", "o").replace("ue", "u")   # Dürnrohr == Duernrohr
    s = re.sub(r"\bst\.?[\s-]", "saint ", s)                         # St-Vulbas == Saint-Vulbas
    s = re.sub(r"\bste\.?[\s-]", "sainte ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    out = []
    for t in s.split():
        if t in STOP or t.isdigit() or re.fullmatch(r"\d+[a-z]?", t) or re.fullmatch(r"\d+kv", t):
            continue
        out.append(t)
    return out


def score(q: list[str], c: list[str]) -> float:
    """Share of query tokens found in the candidate (abbreviations allowed), lightly penalising extra tokens."""
    if not q or not c:
        return 0.0
    hit = 0.0
    for t in q:
        if t in c:
            hit += 1
        elif len(t) == 1 and any(x.startswith(t) for x in c):           # "r" in "r sobota"
            hit += 0.9
        elif len(t) >= 4 and any(x.startswith(t) or t.startswith(x) and len(x) >= 4 for x in c):
            hit += 0.85
        else:
            best = max(difflib.SequenceMatcher(None, t, x).ratio() for x in c)
            if best >= 0.85 and len(t) >= 5:
                hit += best * 0.9
    s = hit / len(q)
    extra = max(0, len(c) - len(q))
    return s - 0.04 * extra


class Matcher:
    def __init__(self, osm: list[dict], overrides_csv: Path | None = None):
        self.by_country: dict[str | None, list[tuple[list[str], dict]]] = defaultdict(list)
        self.first_token: dict[tuple[str | None, str], list[int]] = defaultdict(list)
        for s in osm:
            for n in s["names"]:
                tk = tokens(n)
                if tk:
                    self.by_country[s["country"]].append((tk, s))
        self.overrides = {}
        if overrides_csv and overrides_csv.exists():
            with open(overrides_csv, newline="", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    if row.get("lat") and row.get("lon"):
                        key = (row["country"].strip().upper(), " ".join(tokens(row["jao_name"])))
                        self.overrides[key] = {"lat": float(row["lat"]), "lon": float(row["lon"]),
                                               "name": row["jao_name"], "how": "manual"}
        self.cache: dict = {}

    def find(self, name: str, country: str | None, tso: str | None = None) -> dict | None:
        key = (country, name, tso)
        if key in self.cache:
            return self.cache[key]
        q = tokens(name)
        res = None
        if q:
            ov = self.overrides.get(((country or "").upper(), " ".join(q)))
            if ov:
                res = ov
            else:
                op = TSO_OPERATOR.get((tso or "").upper().replace(" ", ""), None)
                best, bs = None, 0.0
                pools = [country] if country else []
                pools += [c for c in self.by_country if c not in pools]   # neighbours as a fallback
                for i, pool in enumerate(pools):
                    for tk, s in self.by_country.get(pool, []):
                        sc = score(q, tk)
                        if sc < 0.6:
                            continue
                        sc += 0.15 if s["voltage"] >= 200000 else 0.08 if s["voltage"] >= 110000 else 0
                        sc += 0.08 if op and op in s["operator"].lower() else 0
                        sc -= 0 if i == 0 else 0.25                       # other country: needs a clearly better name
                        sc -= 0.05 if s["kind"] == "plant" else 0
                        if sc > bs:
                            best, bs = s, sc
                    if i == 0 and bs >= 1.0:
                        break
                if best and bs >= 0.85:
                    res = {"lat": best["lat"], "lon": best["lon"], "name": best["name"], "osm": best["osm"],
                           "how": "osm", "score": round(bs, 2)}
        self.cache[key] = res
        return res


def split_cne(cne: str) -> list[str]:
    """Substation names from a CNE name like 'Altheim - Sittling 220' or 'PST Roehrsdorf 442'."""
    s = re.sub(r"\(.*?\)", " ", str(cne))
    s = re.sub(r"^\s*(L|PST|TR|TRAFO|AT|T)\s+(\d+\s*kV\s*)?", " ", s, flags=re.I)
    s = re.sub(r"\b\d+\s*kV\b", " ", s, flags=re.I)
    s = re.sub(r"\bN0?\s*\d+\b", " ", s)
    parts = [p.strip(" .") for p in re.split(r"\s+-\s+|\s*/\s*|\s+–\s+", s) if p.strip(" .")]
    if len(parts) == 1 and "-" in parts[0] and " " not in parts[0].strip():
        parts = [p for p in parts[0].split("-") if p]
    return [p for p in parts if tokens(p)][:2]
