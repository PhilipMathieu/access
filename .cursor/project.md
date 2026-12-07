# Access project notes for coding agents

These notes are short on purpose. **The source of truth is `README.md`**, especially its "Reproduce v2" section. Other references:

- `DATA_DICTIONARY.md`: columns and files.
- `HOW_ITS_MADE.md` and `DEVELOPMENT.md`: how the pipeline and the web map are built.
- `results/v2/NOTE.md`: the v2 results write-up.
- `results/S*/REPORT.md`: what each refresh session did.

## What the project does

It measures walking access from Maine's 2020 Census blocks to conserved land, and compares access for residents of disadvantaged areas with everyone else.

- **Equity layers:**
  - CEJST 2.0 `SN_C` is the headline layer.
  - EJI 2024 `RPL_EJI > 0.6666` is the EJI headline.
  - `RPL_SER` and `RPL_EJI >= 0.75` are run as comparisons.
- **Statistic:** a population-weighted 2x2 table with the risk ratio (RR = share of others with access ÷ share of flagged residents with access), at 5–60 minutes.
- **Sensitivity runs** add public parks: PAD-US 4.1 open-access areas, and OSM parks.

## Code layout (`src/`)

| Path | Role |
| --- | --- |
| `fetch_inputs.py` | Verify and download every input pinned in `data/manifest.toml` |
| `config/` | Defaults and input names (`config/inputs.py`) |
| `walk_times/` | Walk network and walk times: `network`, `rebuild`, `snapping`, `multisource` (rustworkx Dijkstra), `access_groups`, `acres` |
| `merging/` | Equity layers attached to blocks (`analysis.py`), public-access mapping (`pub_access.py`) |
| `remerge_v2.py` | Builds `ejblocks`, then the v2 results and grid |
| `analysis/` | `statistical.py` (the single 2x2 path), `results.py`, `equity_comparison.py`, `park_sources.py`, `park_sensitivity.py` |
| `h3_utils/` | Block→H3 crosswalk (`relationship.py`), land clipping (`land.py`), rollup (`rollup.py`) |
| `visualization/` | `hex_figures.py`, `reference_layers.py` (towns and water, with a stub for roads), `web_tiles.py` (PMTiles for `docs/`) |

The old walk-time code (`walk_times/calculate.py`, `algorithms.py`, `find_centroids.py`, `h3utils.py`), h3pandas, and notebooks 0e, 1a/1b and 6–6d were removed in the refresh. Notebooks 2–5 are kept as the record of v1.

## Rules worth knowing

- Run everything through `uv run`, on Python 3.13. Python that reads downloaded data runs with `-I`.
- `data/` is gitignored except `data/manifest.toml` and the snapshots that can't be fetched again.
- **TPL ParkServe** is licensed for personal, non-commercial use only. Never commit or publish anything derived from it.
- **Coordinate systems:** EPSG:26919 (UTM 19N) for areas and distances, EPSG:4326 for tiles.
