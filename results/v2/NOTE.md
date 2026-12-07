# Walking access to conserved land in Maine: v2 results

Refresh of the 2023 analysis (v1), branch `refresh-v2`, December 2026. Every number below comes from a committed file in this repository; the file is named next to each table.

## Headline

The original finding still holds for **permanently conserved land**. Residents of census tracts that CEJST 2.0 marks as disadvantaged are less likely than other Mainers to live within a walk of conserved land:

- **10 minutes:** 20.1% of the 406,799 flagged residents, against 26.9% of everyone else. Risk ratio (RR, others over flagged) **1.339** (95% CI 1.329–1.348).
- **60 minutes:** 75.3% against 91.7%. RR **1.219** (1.217–1.221).

Source: `results/v2/results.json`, `results/v2/grid.csv`. Access means the walk along the OpenStreetMap path network from a block to the nearest conserved parcel (Maine Conserved Lands) takes at most 10 or 60 minutes at 4.5 km/h. The counts weight each 2020 census block by its residents (1,362,359 in all).

With public parks added (PAD-US open-access land plus OpenStreetMap parks), the 10-minute gap disappears (RR 0.913) and the 60-minute gap shrinks (RR 1.120). Much of the land that closes the gap is not conserved, though. Unconserved land can be sold or repurposed, so permanence matters: some disadvantaged neighbourhoods have permanent access and others depend on parks with no conservation protection. Both results are reported below.

## What changed since v1

v1 used CEJST 1.0 and a 2023 walk network. Table from `results/S5b/REPORT.md` (rows also in `results/v1/`, `results/v2a/`, `results/v2-largest/`, `results/v2-allcomp/`, `results/v2/`):

| Version | Equity layer | Network | RR 10 min | RR 60 min |
| --- | --- | --- | --- | --- |
| v1 (published) | CEJST 1.0, `TC > 0` | 2023 | 1.244 | 1.242 |
| v1-tiles | same | Nov 2025 tiles | 1.307 | 1.236 |
| v2a | CEJST 1.0, `TC > 0` | 2026, largest component | 1.338 | 1.235 |
| v2-largest | CEJST 2.0 `SN_C` | 2026, largest component | 1.345 | 1.219 |
| v2-allcomp | CEJST 2.0 `SN_C` | 2026, every component | 1.296 | 1.189 |
| **v2** | CEJST 2.0 `SN_C` | 2026, snap to components ≥ 100 nodes | **1.339** | **1.219** |

Why the numbers moved:

- **Newer data** (2026 network, December 2026 conserved-lands snapshot) raised the 10-minute RR by about 0.03.
- **Method:** assigning each 2020 block to the tract it overlaps most, rather than v1's rounding rule, raised it by about 0.05. The switch from CEJST 1.0 to 2.0 lowered it by about the same amount.
- **Islands:** v2 routes on every connected part of the network, so island residents walk on their own island. Blocks and parcels snap only to network pieces of at least 100 nodes, so stray fragments don't create false access. The net effect against v2-largest is −0.006.

The 60-minute RR barely moved (1.242 → 1.219). The 10-minute gap is larger in v2 than in v1, mostly because of method and data, not a change on the ground.

## Equity layers

v2 also reports three rules from the CDC/ATSDR Environmental Justice Index 2024 (2020 tracts). Of these, `RPL_EJI > 0.6666` is the EJI headline. From `results/v2/grid.csv`:

| Layer | Flagged residents | RR 10 min | RR 60 min |
| --- | --- | --- | --- |
| CEJST 2.0 | 406,799 | 1.339 | 1.219 |
| EJI `RPL_EJI > 0.6666` | 221,855 | 0.998 | 1.111 |
| EJI `RPL_EJI ≥ 0.75` | 96,905 | 1.111 | 1.155 |
| EJI social-economic rank `RPL_SER > 0.6666` | 70,252 | 0.490 | 0.895 |

The layers disagree because they flag different places, and in Maine, place largely determines access (`results/v2/equity_comparison/explanation.md`):

- **CEJST 2.0** needs low income plus a burden, mostly energy, health or climate. 64% of its flagged residents are rural.
- **`RPL_EJI`** is lifted in rural Maine by the health module.
- **`RPL_SER`** drops the health module and flags dense urban tracts near small conserved parcels. Its flagged residents have *more* access than others.

The overlaps show where the gaps concentrate (`results/v2/equity_comparison/overlap.csv`). Residents flagged by CEJST 2.0 only have a 10-minute RR of 1.42 against residents no layer flags; residents flagged by both CEJST 2.0 and EJI have 1.69. A small pocket flagged by both CEJST 2.0 and SER, **2,577 residents, has 1.9% access within 10 minutes (RR 13.4)**.

## Density

Rural residents live farther from everything, so part of each gap reflects density. Reweighting each flagged group to the density mix of unflagged residents gives the following, from `results/v2/equity_comparison/band_standardized.csv` (tract bands) and `band_standardized_block.csv` (block quintiles):

| Layer | Crude 10 | Tract bands 10 | Block quintiles 10 | Crude 60 | Block quintiles 60 |
| --- | --- | --- | --- | --- | --- |
| CEJST 2.0 | 1.339 | 1.258 | 1.486 | 1.219 | 1.204 |
| EJI > 0.6666 | 0.998 | 1.093 | 1.344 | 1.111 | 1.205 |
| EJI ≥ 0.75 | 1.111 | 1.258 | 1.532 | 1.155 | 1.298 |
| SER > 0.6666 | 0.490 | 1.041 | 0.882 | 0.895 | 1.155 |

Adjusting by block density *widens* the CEJST and EJI gaps: within the same density, flagged residents have less access. The SER rule stays below 1 at 10 minutes (0.88 with quintiles, 0.91 with deciles), so even in dense areas SER-flagged residents have more nearby conserved land. At 60 minutes every layer is above 1 after adjustment. The adjusted SER figure depends on a thin, sparse bin of 1,214 residents (`results/S7d/REPORT.md`).

## Parks and permanence

Two sensitivity runs add public parks as destinations (`results/S7f/`, `results/v2-padus/`, `results/v2-padus-osm/`):

- **v2-padus** adds 267 PAD-US 4.1 open-access polygons (3,551.7 acres) not already in conserved lands.
- **v2-padus-osm** also adds 743 OpenStreetMap parks (9,184.7 acres).

Source: `results/S7f/destinations.json`. The RRs come from `results/S7f/delta_tables.md`:

| Layer | Walk | v2 | v2-padus | v2-padus-osm |
| --- | --- | --- | --- | --- |
| CEJST 2.0 | 10 | 1.339 | 1.033 | 0.913 |
| CEJST 2.0 | 60 | 1.219 | 1.194 | 1.120 |
| EJI > 0.6666 | 10 | 0.998 | 0.743 | 0.716 |
| EJI > 0.6666 | 60 | 1.111 | 1.073 | 1.025 |

The added parks sit in service centres where many flagged residents live, so the 10-minute gap reverses. The 60-minute gap is rural residents beyond walking range of any destination, and town parks cannot close it.

To show how much access depends on land that isn't conserved, `results/v2/permanence.csv` splits each block's residents into three groups:

- **permanent:** conserved land within the walk;
- **park only:** a public park but no conserved land within the walk;
- **none:** neither.

Built by `src/analysis/park_sensitivity.py permanence`; checked against both grids in `results/S8/permanence_check.json`.

| Layer | Walk | Flagged: permanent / park only / none | Others: permanent / park only / none |
| --- | --- | --- | --- |
| CEJST 2.0 | 10 | 20.1% / 18.7% / 61.2% | 26.9% / 8.5% / 64.6% |
| CEJST 2.0 | 60 | 75.3% / 8.7% / 16.0% | 91.7% / 2.3% / 5.9% |
| EJI > 0.6666 | 10 | 24.9% / 22.9% / 52.2% | 24.8% / 9.3% / 65.8% |
| EJI > 0.6666 | 60 | 79.4% / 9.7% / 10.8% | 88.2% / 3.2% / 8.6% |

CEJST-flagged residents are more than twice as likely as others to rely only on unprotected parks: 18.7% against 8.5% at 10 minutes. Most of the parks-included access gain for flagged residents is in that "park only" group.

The towns differ sharply (CEJST 2.0 flagged residents, 10 minutes):

| Town | Flagged residents | Permanent | Park only | None |
| --- | --- | --- | --- | --- |
| Portland | 18,082 | 71.6% | 25.3% | 3.1% |
| Auburn | 6,609 | 60.5% | 26.1% | 13.5% |
| Bangor | 12,214 | 54.0% | 0.0% | 46.0% |
| Lewiston | 21,987 | 1.2% | 74.3% | 24.4% |

Flagged Lewiston residents almost all reach a park, but only 1.2% reach conserved land. South Portland has no CEJST-flagged tracts, yet 44.2% of its residents have park-only access within 10 minutes. The pattern is the same for children under 18: 18.5% permanent, 20.1% park only.

## Limitations

- **Network, not straight-line, distance.** Walk times follow the OpenStreetMap path network, which is more realistic than straight-line buffers but only as complete as OSM. Each block starts at its centroid, and each parcel is reached at its centroid's nearest node (`src/walk_times/snapping.py`). Walks to large parcels are therefore overstated, because the parcel's edge is closer than its centroid. The S7e reach figures are a rough straight-line proxy, not walk times.
- **Municipal gaps in the conserved-lands layer.** Maine Conserved Lands records few town parks. It covers 506 of 1,416 OSM parks statewide, 0 of 28 in Lewiston and 2 of 36 in South Portland (`results/S7e/REPORT.md`). Some "no access" in v2 is missing data, not missing land; the parks runs bound that effect.
- **OSM coverage.** OSM parks are mapped unevenly by volunteers. Untagged parks are missed, and tagged ones may not be public.
- **Units and hexes (MAUP).** Results are computed per block. Hexagons are for maps only. Classifying whole hexes as disadvantaged changes the CEJST 10-minute RR to 1.399 at H3 res 8 and 1.343 at res 9 (`results/S7c/REPORT.md`), so the block RR stays the headline.
- **Blocks with no land.** Seven populated blocks (24 residents) have no land area after water is removed. They are counted but cannot be drawn (`results/S7c/crosswalk.json`).
- **Equity layers are tract-level.** Every resident of a flagged tract is treated as flagged.

## Data sources and licences

- Census blocks, tracts, towns and water: US Census Bureau TIGER/Line 2020, and population from P.L. 94-171 (public domain).
- Conserved lands: Maine Conserved Lands, Maine GeoLibrary / DACF, snapshot of 2026-12-06 (no licence stated).
- CEJST 2.0 (CC0) and CEJST 1.0 for v1 comparisons; CDC/ATSDR EJI 2024 (public domain).
- Walk network and OSM parks: © OpenStreetMap contributors, available under the Open Database License (ODbL 1.0). The extract is from Geofabrik.
- PAD-US 4.1: USGS Gap Analysis Project, public domain. https://doi.org/10.5066/P96WBCHS
- NE Protected Open Space was compared in S7e but is **not used** in any result.
- TPL ParkServe is **not used** in any result, tile or map, because its terms forbid redistribution.

The pinned inputs, with checksums and licences, are listed in `data/manifest.toml`. The web map (`docs/`) shows these results with H3 hexagons, and its parks toggle switches between v2 and v2-padus-osm.
