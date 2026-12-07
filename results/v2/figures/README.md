# v2 figures

Made by `src/visualization/hex_figures.py` (refresh S7):

```bash
uv run python -I src/visualization/hex_figures.py crosswalk   # block-to-hex crosswalks, data/blocks/
uv run python -I src/visualization/hex_figures.py hexes       # hex tables + 2x2 gate, data/hexes/2026-12-06/
uv run python -I src/visualization/hex_figures.py figures     # this folder
```

All maps show the v2 headline: CEJST 2.0 `SN_C`, all conserved land, walk graph snapped to components of at least 100 nodes (`MIN_all_land_min100`). Every resident keeps their own block's walk time and equity flag; a block's residents are spread over its hexes by area. Hexes with no residents are drawn as grey land. A hex counts as disadvantaged when more than 50% of its residents live in disadvantaged tracts (decision 7). Colours: one single-hue sequential ramp (matplotlib `Blues`, from 15%) for every map, with dark-orange outlines for disadvantaged hexes. No basemap: the grey land is the union of TIGER 2020 blocks with land area.

| File | What it shows | Inputs |
| --- | --- | --- |
| `hex_res8_access10.png` / `.svg` | Statewide, res 8: share of each hex's residents within a 10-minute walk of conserved land | `data/hexes/2026-12-06/hexes_res8.parquet` (`access_10_share`) |
| `hex_res8_disadvantaged_cejst2.png` / `.svg` | Statewide, res 8: share of residents in CEJST 2.0 disadvantaged tracts, with hexes above 50% outlined | `hexes_res8.parquet` (`disadvantaged_share`, `disadvantaged_hex`) |
| `hex_res8_walk_minutes.png` / `.svg` | Statewide, res 8: population-weighted mean walk minutes to the nearest conserved land, over residents who reach it within 60 minutes; hatched hexes have no such resident. The note gives the share of residents with nothing within 60 minutes (13.2%) | `hexes_res8.parquet` (`walk_min_mean`, `no_access_60_share`) |
| `hex_res9_access10_portland.png` | Portland inset, res 9: share within 10 minutes, disadvantaged hexes outlined | `hexes_res9.parquet` |
| `hex_res9_access10_lewiston_auburn.png` | Lewiston–Auburn inset, same encoding | `hexes_res9.parquet` |
| `hex_res9_access10_bangor.png` | Bangor inset, same encoding | `hexes_res9.parquet` |
| `rr_versions_and_grid.png` / `.svg` | Risk ratio (95% CI) at 10 and 60 minutes: (top) across the delta-table versions v1 → v2; (bottom) the v2 grid of 4 equity layers × 3 public-access variants, all residents | `results/{v1,v1-tiles,v1.1-tiles,v2a,v2-largest,v2-allcomp,v2}/results.json`, `results/v2/grid.csv` |

The hex maps also read `data/raw/tiger2020/2026-12-06/tl_2020_23_tabblock20.zip` for the land outline (cached as `data/hexes/2026-12-06/maine_land_outline.parquet`). The inset frames are fixed lon/lat boxes of about 16 × 13 km (`INSETS` in the script), not municipal boundaries.

Data dates: 2020 Census P.L. 94-171 and TIGER 2020 blocks; Maine Conserved Lands snapshot of 2026-12-06 (layer last edited 2026-12-04); OSM walk network from the Geofabrik extract of 2026-12-05; CEJST 2.0 (Zenodo); EJI 2024; walk speed 4.5 km/h.
