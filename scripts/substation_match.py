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
trafo trafos transformer transformator pst ss sammelschiene busbar coupler kuppel
weiss schwarz rot blau gelb grun gruen wit zwart rood blauw geel black white red blue green
ge sw ws rt bl gn nord sud ost west
se est es at ats atr ptr
""".split())
STOP_F = {w.replace("ae", "a").replace("oe", "o").replace("ue", "u") for w in STOP}


# abbreviations used by TSOs in CNEC names
ABBREV = {"mee": "meeden", "avlgm": "avelgem", "drt": "doetinchem", "gtbg": "geertruidenberg", "kriml": "krimpen",
          "mbr": "maasbracht", "zvl": "zandvliet", "doel": "doel"}


def _fold(t: str) -> str:
    return t.replace("ae", "a").replace("oe", "o").replace("ue", "u")


def strip_accents(s: str) -> str:
    s = s.replace("ß", "ss").replace("ł", "l").replace("Ł", "L").replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFKD", s)
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def tokens(name: str) -> list[str]:
    s = strip_accents(str(name)).lower()
    s = re.sub(r"\bst(\.\s*|[\s-]+)", "saint ", s)                  # St-Vulbas, St.Peter == Saint ...
    s = re.sub(r"\bste(\.\s*|[\s-]+)", "sainte ", s)
    s = re.sub(r"([a-z])(\d)", r"\1 \2", s)                         # AVLGM380 -> avlgm 380
    s = re.sub(r"[^a-z0-9]+", " ", s)
    out = []
    for t in s.split():
        if t in STOP or any(ch.isdigit() for ch in t):              # numbers and codes like TA01
            continue
        t = ABBREV.get(t, t)
        t = _fold(t)                                                # Dürnrohr == Duernrohr
        if t in STOP_F or t in out:
            continue
        out.append(t)
    return out


def score(q: list[str], c: list[str]) -> float:
    """Share of query tokens found in the candidate (abbreviations allowed), lightly penalising extra tokens."""
    if not q or not c:
        return 0.0
    hit, total = 0.0, 0.0
    for t in q:
        w = 0.2 if len(t) == 1 else 1.0           # lone letters (circuit names like "Y", "Z") count less
        total += w
        if t in c:
            hit += w
        elif len(t) == 1 and any(x.startswith(t) for x in c):           # "r" in "r sobota"
            hit += w * 0.9
        elif len(t) >= 5 and any(x.startswith(t) or t.startswith(x) and len(x) >= 5 for x in c):
            hit += 0.8
        else:
            best = max(difflib.SequenceMatcher(None, t, x).ratio() for x in c)
            if best >= 0.85 and len(t) >= 5:
                hit += best * 0.9
    if not any(len(t) > 1 for t in q):
        return 0.0
    s = hit / total
    extra = max(0, len(c) - len(q))
    s -= 0.04 * extra
    # the candidate's whole name is at the start of the query ("lambsheim" in "lambsheim buerst w")
    if c and q[: len(c)] == c and len(c[0]) >= 3:
        s = max(s, 1.0 - 0.03 * (len(q) - len(c)))
    return s


class Matcher:
    def __init__(self, osm: list[dict], overrides_csv: Path | None = None):
        self.by_country: dict[str | None, list[tuple[list[str], dict]]] = defaultdict(list)
        # token index per country: exact token and 4-letter prefix -> candidate positions
        self.index: dict[tuple[str | None, str], set[int]] = defaultdict(set)
        for s in osm:
            for n in s["names"]:
                tk = tokens(n)
                if tk:
                    lst = self.by_country[s["country"]]
                    lst.append((tk, s))
                    for t in tk:
                        if len(t) >= 2:
                            self.index[(s["country"], t)].add(len(lst) - 1)
                            self.index[(s["country"], "~" + t[:4])].add(len(lst) - 1)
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
                    lst = self.by_country.get(pool, [])
                    cand = set()
                    for t in q:
                        if len(t) >= 2:
                            cand |= self.index.get((pool, t), set()) | self.index.get((pool, "~" + t[:4]), set())
                    for tk, s in (lst[j] for j in cand):
                        sc = score(q, tk)
                        if sc < 0.6:
                            continue
                        sc += 0.15 if s["voltage"] >= 200000 else 0.08 if s["voltage"] >= 110000 else 0
                        sc += 0.08 if op and op in s["operator"].lower() else 0
                        sc -= 0 if i == 0 else 0.15                       # other country: needs a clearly better name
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


def clean_cne(cne: str) -> str:
    s = re.sub(r"\(.*?\)", " ", str(cne))
    s = re.sub(r"^\s*Y\s*-\s*", " ", s)                              # "Y-Oberzier (...)" three-terminal lines
    s = re.sub(r"^\s*(L|PST|TR|TRAFO|AT|T|LINE|LIGNE)\s+(\d+\s*kV\s*)?", " ", s, flags=re.I)
    s = re.sub(r"\b\d+\s*kV\b", " ", s, flags=re.I)
    s = re.sub(r"\bN0?\s*\d+\b", " ", s)
    return re.sub(r"\s+", " ", s).strip(" .")


def candidate_splits(cne: str) -> list[list[str]]:
    """Possible ways to read substation names out of a CNE name, best guesses first."""
    s = clean_cne(cne)
    out = []
    spaced = [p.strip(" .") for p in re.split(r"\s+[-–/]\s+", s) if p.strip(" .")]
    if len(spaced) >= 2:
        out.append(spaced[:2])
    # hyphens without spaces: try every cut of the hyphen-separated pieces into two names
    head = spaced[0] if spaced else s
    words = head.split(" ")
    first = words[0]
    if "-" in first:
        pieces = [p for p in first.split("-") if p]
        rest = " ".join(words[1:])
        for k in range(1, len(pieces)):
            out.append(["-".join(pieces[:k]), "-".join(pieces[k:]) + (" " + rest if rest else "")])
    out.append([head])
    if len(spaced) >= 2:
        out.append([spaced[0]])
    seen, uniq = set(), []
    for cand in out:
        cand = [c for c in cand if tokens(c)]
        key = tuple(cand)
        if cand and key not in seen:
            seen.add(key); uniq.append(cand)
    return uniq


def split_cne(cne: str) -> list[str]:
    c = candidate_splits(cne)
    return c[0] if c else []


def locate_cne(cne: str, country: str | None, tso: str | None, matcher: "Matcher") -> list[tuple[str, dict | None]]:
    """Pick the reading of the CNE name whose substations match best (two matched names beat one)."""
    best, best_key = [], (-1, -1.0)
    for cand in candidate_splits(cne):
        res = [(part, matcher.find(part, country, tso)) for part in cand]
        found = [m for _, m in res if m]
        key = (len(found), sum(m.get("score", 1.5) for m in found) / max(1, len(cand)))
        if key > best_key:
            best, best_key = res, key
        if len(found) == 2:
            break
    return best
