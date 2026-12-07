# Data Dictionary

This guide lists the data files behind the v2 results and the web map: where each comes from, which command makes it, and what its columns mean. The commands for a full rebuild, in order, are in [README.md, "Reproduce v2"](README.md#reproduce-v2).

## Table of Contents

- [Web map files](#web-map-files)
- [Tile columns](#tile-columns)
- [Pinned inputs](#pinned-inputs)
- [Intermediate data](#intermediate-data)
- [Results](#results)
- [Legacy v1 files and scripts](#legacy-v1-files-and-scripts)

---

## Web map files

**Location**: `docs/data/`. These are read by `docs/index.html` and `docs/print.html` through `docs/js/access-layers.js`.

| File | Layers | Built from | Size |
| --- | --- | --- | --- |
| `hexes.pmtiles` | `hex8` (zoom 5–10), `hex9` (zoom 11–12, overzoomed beyond) | `data/hexes/2026-12-06/hexes_res{8,9}.parquet` plus the parks access rollup | 27.9 MiB |
| `blocks.pmtiles` | `blocks` (zoom 9–13) | `data/blocks/tl_2020_23_tabblock20_land.parquet` and `data/ejblocks/2026-12-06/ejblocks.parquet` | 26.2 MiB |
| `tracts.pmtiles` | `cejst2_tracts`, `eji_tracts` (zoom 4–12) | land blocks dissolved to tracts, `results/v2/equity_comparison/{cejst2,eji}_tracts.csv` | 7.2 MiB |
| `conserved_lands.pmtiles` | `conserved_lands` (zoom 4–13) | pinned Maine Conserved Lands snapshot (`conserved_lands` in `data/manifest.toml`) | 11.7 MiB |

All four are built by `src/visualization/web_tiles.py` (tippecanoe v2.79.0 and tile-join):

```bash
uv run python -I src/visualization/web_tiles.py layers   # data/tiles/2026-12-06/*.geojsonl
uv run python -I src/visualization/web_tiles.py tiles    # docs/data/*.pmtiles, results/S8/tiles.json
uv run python -I src/visualization/web_tiles.py all      # both
```

The builds are reproducible: running `all` again gives byte-identical tilesets. `results/S8/tiles.json` records the exact tippecanoe commands, sizes and SHA-256 hashes. `results/S8/tile_layers.json` records feature counts and the hashes of every input. The script stops if any tileset exceeds 50 MB.

Every tileset carries this attribution: US Census Bureau TIGER/Line 2020 and P.L. 94-171; Maine Conserved Lands (Maine GeoLibrary); CEJST 2.0; CDC/ATSDR EJI 2024; PAD-US 4.1 (USGS, public domain); walk network and parks © OpenStreetMap contributors, ODbL. The map's attribution control repeats it. TPL ParkServe is never read. No OSM or PAD-US park polygons are put in the tiles; only the access shares derived from them are.

To view the map locally, run `docs/serve.sh` (PMTiles needs HTTP range requests).

---

## Tile columns

### `hex8`, `hex9` (H3 cells at resolution 8 and 9)

Cells with no residents are dropped: 65,847 res-8 and 420,332 res-9 cells remain, holding all 1,362,359 residents. Residents are spread over cells by each block's land area (S7c crosswalk). Shares are population-weighted, so the hex counts rebuild the block 2x2 exactly.

| Column | Meaning |
| --- | --- |
| `h3id` | H3 cell id |
| `pop` | 2020 residents (`P1_001N`) in the cell, 1 decimal (fractional because blocks are split) |
| `pop_u18` | residents under 18 |
| `acc10`, `acc60` | share (0–1) of residents with conserved land within 10 / 60 minutes (v2 headline, `MIN_all_land_min100`) |
| `acc10_parks`, `acc60_parks` | the same with public parks included (v2-padus-osm, `MIN_all_land_min100_padus_osm`); always ≥ `acc10` / `acc60` |
| `walk_min_mean` | mean walk minutes to conserved land among residents with land within 60 minutes; empty when none |
| `dis_cejst2` | share of residents in CEJST 2.0 disadvantaged tracts (`SN_C`) |
| `dis_eji` | share in EJI 2024 tracts with `RPL_EJI > 0.6666` |
| `dis_eji_ser` | share in tracts with `RPL_SER > 0.6666` |
| `dis_eji_q75` | share in tracts with `RPL_EJI ≥ 0.75` |

### `blocks` (populated 2020 census blocks, clipped to land)

30,548 blocks. Seven of them (24 residents) have no land area and keep their full TIGER polygon.

| Column | Meaning |
| --- | --- |
| `GEOID20` | 2020 block id |
| `P1_001N`, `POP_U18` | residents, residents under 18 |
| `DISADV_CEJST2`, `DISADV_EJI`, `DISADV_EJI_SER`, `DISADV_EJI_Q75` | 1 if the block's tract is flagged by that layer, else 0 |
| `RPL_EJI`, `RPL_SER` | EJI 2024 percentile ranks of the block's 2020 tract |
| `MIN_all_land_min100` | walk minutes to the nearest conserved parcel of any access class; empty if none within 60 |
| `MIN_excl_no_access_min100` | the same, excluding parcels with no public access |
| `MIN_allowed_only_min100` | the same, counting only parcels where access is allowed |
| `AC_10_all_land_min100`, `AC_60_all_land_min100` | acres of conserved land reachable within 10 / 60 minutes |
| `MIN_all_land_min100_padus_osm` | walk minutes with PAD-US open-access land and OSM parks added (S7f) |

### `cejst2_tracts` (2010 tracts)

| Column | Meaning |
| --- | --- |
| `GEOID10` | 2010 tract id |
| `residents` | 2020 residents assigned to the tract |
| `SN_C` | 1 if CEJST 2.0 marks the tract disadvantaged (the v2 headline flag) |
| `SN_GRAND`, `ADJ_ET` | CEJST 2.0 grandfathered and adjacency flags |
| `TC`, `CC` | CEJST 2.0 thresholds and categories exceeded |

### `eji_tracts` (2020 tracts)

| Column | Meaning |
| --- | --- |
| `GEOID` | 2020 tract id |
| `residents` | 2020 residents |
| `RPL_EJI`, `RPL_SER` | EJI 2024 overall and social-economic percentile ranks |
| `DISADV_EJI`, `DISADV_EJI_SER`, `DISADV_EJI_Q75` | 1 if `RPL_EJI > 0.6666`, `RPL_SER > 0.6666`, `RPL_EJI ≥ 0.75` |

### `conserved_lands`

12,849 parcels from the 2026-12-06 snapshot.

| Column | Meaning |
| --- | --- |
| `CL_UNIQUEID`, `PARCEL_NAME` | parcel id and name |
| `HOLD1_NAME`, `HOLD1_TYPE` | primary holder and holder type |
| `PUB_ACCESS` | public access as recorded |
| `ACCESS_CLASS` | v2 access group (`allowed`, `none`, `unknown`, `restricted`), from `data/reference/pub_access_mapping.csv` |
| `CALC_AC` | acres |

---

## Pinned inputs

Every input is an `[[input]]` entry in **`data/manifest.toml`**. Each entry has its URL, SHA-256, size, retrieval date, licence and `refetchable` flag. Downloads go to `data/raw/<source>/<date>/`, which is not committed.

```bash
uv run python -I src/fetch_inputs.py verify    # check every entry
uv run python -I src/fetch_inputs.py fetch     # download missing refetchable entries
```

| Input (manifest name) | Used for | Refetchable |
| --- | --- | --- |
| `tiger2020_blocks`, `tiger2020_cousub`, `tiger2020_areawater_*` | blocks, towns, land clipping | yes |
| `census_pl2020_blocks` | 2020 residents and under-18 (made by `fetch_inputs.py census`, needs a Census API key) | snapshot |
| `block_relationship_2010_2020` | 2010–2020 block relationship | yes |
| `cejst2_usa`, `cejst1_maine` | CEJST 2.0 (headline), CEJST 1.0 (v1 comparison) | yes / no |
| `eji2024_maine_csv`, `eji2024_technical_documentation` | EJI 2024 | yes |
| `conserved_lands` | destinations (made by `fetch_inputs.py conserved-lands`) | no (snapshot) |
| `osm_geofabrik_maine` | walk network, OSM parks | no (snapshot) |
| `padus41_maine_fee`, `padus41_metadata_fgdc` | PAD-US 4.1 open-access land (S7f) | no / yes |
| `nepos_v1_2_*` | S7e comparison only, not used in results | yes |
| `parkserve_2026_05`, `parkserve_terms_2023` | S7e comparison only; downloaded by hand, never redistributed | no |

Entries marked "no" cannot be downloaded again, because the source changes or blocks automated clients. The two the headline depends on, the conserved-lands snapshot and the Geofabrik extract, are committed under `data/raw/conserved_lands/2026-12-06/` and `data/raw/geofabrik/2026-12-06/` (commit `ed9f63b`). The others (CEJST 1.0, PAD-US Maine Fee, ParkServe) need archived copies.

---

## Intermediate data

Everything under `data/` is gitignored except `data/manifest.toml`, `data/reference/` and the two committed snapshots above.

| Path | Made by | Contents |
| --- | --- | --- |
| `data/graphs/2026-12-06-allcomponents/` | `walk_times.rebuild graph --retain-all` | walk graph |
| `data/walk_times/2026-12-06-min100/` | `walk_times.rebuild snap/times/acres --min-component-nodes 100` | block walk minutes and acres per access group |
| `data/ejblocks/2026-12-06/ejblocks.parquet` | `remerge_v2.py ejblocks` | one row per block: residents, equity flags, `MIN_*` and `AC_*` columns |
| `data/blocks/tl_2020_23_tabblock20_land.parquet` | `hex_figures.py crosswalk` | blocks clipped to land (EPSG:26919); `land_status = fallback` means no land |
| `data/blocks/tl_2020_23_tabblock20_h3_{8,9}.parquet` | `hex_figures.py crosswalk` | block-to-hex crosswalk (`GEOID20`, `h3id`, `area_fraction`, `pop_fraction`) |
| `data/hexes/2026-12-06/hexes_res{8,9}.parquet` | `hex_figures.py hexes` | hex tables, including empty cells |
| `data/park_sources/s7f/`, `data/walk_times/2026-12-06-padus{,-osm}/` | `park_sensitivity.py destinations/times` | added park destinations and walk times |
| `data/tiles/2026-12-06/` | `web_tiles.py layers/tiles` | GeoJSON sequences and per-layer PMTiles |

---

## Results

Committed under `results/`. Start with `results/v2/NOTE.md`.

| Path | Contents |
| --- | --- |
| `results/v2/results.json`, `grid.json`, `grid.csv` | v2 headline record and the full grid (4 equity layers × 3 access variants × all / under-18 × 10 and 60 minutes) |
| `results/v2/permanence.csv` | permanent / park-only / no access by equity layer, statewide and for 5 towns (S8) |
| `results/v2/equity_comparison/` | why the equity layers disagree (S7b, S7d); see its `README.md` |
| `results/v2/figures/` | hex maps |
| `results/v2-padus/`, `results/v2-padus-osm/` | parks sensitivity records and grids (S7f) |
| `results/v1/`, `v2a/`, `v2-largest/`, `v2-allcomp/`, `v1*-tiles/` | earlier versions for the delta table |
| `results/S<n>/` | per-session reports, gates and summaries |

---

## Legacy v1 files and scripts

These are kept for the v1 history and are not part of the v2 pipeline:

- `src/convert_to_pmtiles.py`: the old single-file converter. Use `web_tiles.py` instead.
- `src/update_data_sources.py`, `src/probe_data_sources.py`, `src/crop_cejst_to_state.py`, `src/download_graphs.py` and `src/run_pipeline.py`: the v1 download and pipeline tooling. v2 inputs come from `data/manifest.toml` via `fetch_inputs.py`.
- `data/data_source_metadata.json`: still updated by `fetch_inputs.py conserved-lands`.
- `notebooks/`: the v1 notebook sequence. They document the 2023 analysis and are not rerun for v2.
- The v1 `cejst.pmtiles` layer was removed in S8. CEJST 2.0 and EJI tracts are in `tracts.pmtiles`.
