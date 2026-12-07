# S7e report: park sources compared

Session S7e of the access-analysis refresh, branch `refresh-v2`, 2026-12-06. This is a comparison only: no walk times were run and the headline is unchanged.

The session subagent produced this text. The harness blocked the subagent from creating this file, so the orchestrator wrote it. The orchestrator checked it independently: `uv run pytest` gives 296 passed, and the output files are present.

## Sources

| Source | Status | Manifest entries | Licence |
| --- | --- | --- | --- |
| TPL ParkServe | **Not obtained.** tpl.org returns HTTP 403 (Cloudflare) to automated clients, for both the downloads and the Terms of Use. The session stopped for this source as instructed | — | not read |
| New England Protected Open Space v1.2 (Harvard Forest / Highstead) | Pinned. Data circa May 2021 | `nepos_v1_2_gdb`, `nepos_v1_2_metadata` | CC BY 4.0; fine for tiles with attribution |
| PAD-US 4.1, Fee layer, Maine (USGS) | Pinned. The ScienceBase Maine zip needs a JavaScript file manager or an authorised API, so this is a snapshot of the official USGS PAD-US 4.1 MapServer, filtered to Maine (6,609 rows) | `padus41_maine_fee`, `padus41_metadata_fgdc` | Public domain; cite DOI 10.5066/P96WBCHS |

**Key finding:** PAD-US's Maine municipal parks come from TPL ParkServe (336 rows, May 2023). NE POS carries an older copy of the same data, through PAD-US v2.1.

## OSM parks covered by each source

A park counts as covered when at least 50% of its area lies inside the source. CL is conserved lands.

| Town (OSM parks) | CL | NE POS | PAD-US | CL+NE POS | CL+PAD-US | CL+both |
| --- | --- | --- | --- | --- | --- | --- |
| South Portland (36) | 2 | 7 | 7 | 7 | 7 | 7 |
| Portland (67) | 17 | 24 | 51 | 24 | 51 | 51 |
| Lewiston (28) | 0 | 13 | 13 | 13 | 13 | 13 |
| Auburn (20) | 5 | 14 | 15 | 14 | 15 | 15 |
| Bangor (34) | 31 | 32 | 32 | 32 | 32 | 32 |
| Augusta (23) | 8 | 9 | 9 | 9 | 9 | 9 |
| Biddeford (20) | 10 | 10 | 10 | 10 | 10 | 10 |
| Maine (1,416) | 506 | 629 | 645 | 653 | 681 | 685 |

Acres and playgrounds are in `coverage.csv`.

## Additions beyond conserved lands

| Town | PAD-US | NE POS |
| --- | --- | --- |
| South Portland | 7 polygons, 199 ac | 7 polygons, 199 ac |
| Lewiston | 33 polygons, 93 ac | 33 polygons, 93 ac |
| Portland | 79 polygons, 877 ac | 9 polygons, 303 ac |

- Statewide, only 13,056 of NE POS's 92,204 added acres are publicly accessible ("allowed").
- The named additions per town are in `additions_top.csv`, with totals in `additions_summary.csv`.

## Reach (rough proxy, not walk times)

Share of residents in blocks within 800 m straight-line distance of allowed-access polygons, shown as all residents / CEJST 2.0 disadvantaged. South Portland has no disadvantaged residents.

| Town | CL | CL+PAD-US | CL+OSM |
| --- | --- | --- | --- |
| South Portland | 31.5 / — | 70.2 / — | 99.2 / — |
| Portland | 86.5 / 91.6 | 100 / 100 | 99.8 / 100 |
| Lewiston | 32.2 / 25.6 | 79.2 / 94.7 | 87.2 / 95.6 |
| Maine | 50.1 / 39.7 | 56.8 / 51.2 | 62.0 / 57.1 |

## Recommendation (subagent)

- **Source:** use CL + PAD-US 4.1 (Fee, `Pub_Access = OA`) for the "conserved land + municipal parks" sensitivity run, and drop NE POS.
- **Tiles:** PAD-US is public domain, so it can go in the tiles. First confirm that its ParkServe-sourced rows carry no condition from TPL.
- **Gap:** Lewiston is still largely uncovered by every source (13 of 28 OSM parks).

## Files

| Path | What it is |
| --- | --- |
| `src/analysis/park_sources.py` | Code (CLI) |
| `results/S7e/coverage.csv` | Coverage of OSM parks and playgrounds |
| `results/S7e/additions_top.csv`, `additions_summary.csv` | Additions beyond conserved lands |
| `results/S7e/reach.csv` | Reach proxy |
| `results/S7e/licences.md` | Licence findings |
| `results/S7e/facts.json` | Facts |
| `results/S7e/park_sources_sp_lewiston.png` | Figure |

49 new tests (296 in total).

## Commits

- `024d940` refresh S7e: pin NE POS v1.2 and PAD-US 4.1 (Maine) and add the park-source comparison
- `8db0ea2` refresh S7e: coverage, additions and reach tables, licences and figure
- (this report) refresh S7e: session report
