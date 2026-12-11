# Core active flow-based constraints map

An interactive map of the **active (binding) flow-based constraints** in Core day-ahead market coupling, built from the
[JAO Publication Tool](https://publicationtool.jao.eu/core/activeFbConstraints) and updated twice a day.
The map is accessible at [this link](https://giacomobastianel.github.io/Active_FB_constraints_CORE/#m=mtu&mtu=2026-12-10T13%3A15Z).

**Single MTU** – pick any market time unit since Core flow-based go-live (9 June 2022):

- every active CNEC drawn at its substations, colour and width by **shadow price** (€/MW)
- zones coloured by their **price relative to the Core average** in that MTU (rebuilt from JAO's price spreads)
- a table with shadow price, RAM / Fmax, contingency, the **zone pair** that loads the CNEC most (largest zone-to-zone PTDF)
  and the **price spread** between those two zones, plus the Core-wide spread (max − min)

**Statistics** – for any period (all time, last 30/90 days, last 12 months, a year, a month or a custom range) and any
zone (by the TSO that owns the CNEC):

- the most recurrent constraints, ranked by active hours, sum of shadow prices or highest shadow price, grouped per
  network element or per CNEC (element + contingency)
- per element: active hours and share of time, average / max shadow price, average spread (zone pair and Core),
  contingencies, active hours per month and the list of individual occurrences with their spreads
  (click one to jump to that MTU)

The selected view is kept in the URL, so links can be shared.

## Locations

JAO does not publish coordinates. The substation names in each CNEC name (e.g. `Meeden-Diele 380 Z`,
`Nosovice - Varin`, `R.Sobota - Sajoivanka`) are matched to named substations and power plants from
**OpenStreetMap**, preferring the TSO's country, high voltage and the TSO as operator. A line is drawn when both ends are
found, a dot when only one is. Elements that can't be matched are shown at their zone's centre with a dashed outline
("approx."); external constraints such as the ALEGrO limits are shown as "virtual".

`data/substation_matching.csv` lists how every element was located. To fix one, add a row to
`data/substation_overrides.csv`:

```csv
country,jao_name,lat,lon
DE,Diele,53.1244,7.3089
```

`jao_name` is the substation as written in the CNEC name, `country` the country of the TSO that owns the CNEC.
The next run (or `python scripts/build.py`) picks it up.

## How it works

```
GitHub Action (13:23 and 19:23 CET)
  scripts/fetch_jao.py          -> data/raw/active/YYYY-MM.csv.gz    active constraints (shadowPrices endpoint)
                                -> data/raw/spread/YYYY-MM.csv.gz    price spreads per border (priceSpread endpoint)
  scripts/fetch_substations.py  -> data/osm_substations.json.gz      OpenStreetMap substations (monthly)
  scripts/build.py              -> docs/data/                        files for the page
GitHub Pages serves docs/
```

- JAO's `border_A_B` price spread is price(B) − price(A); zone prices are rebuilt relative to the Core average.
- With 15-minute MTUs (since October 2025) active hours are counted as 0.25 h per MTU.

## Setup

1. **Settings → Actions → General → Workflow permissions**: *Read and write permissions*.
2. **Actions → Update data → Run workflow** (the first run downloads the full history; run it again if it stops
   after its time budget).
3. **Settings → Pages**: *Deploy from a branch*, `main`, folder `/docs` (or `/ (root)`: the root page redirects).

### Running locally

```bash
pip install -r requirements.txt
python scripts/fetch_jao.py --start 2025-01-01
python scripts/fetch_substations.py
python scripts/build.py
python -m http.server -d docs 8000
```

Data: JAO Publication Tool. Substations © OpenStreetMap contributors (ODbL). Borders: Natural Earth.
