[![pages-build-deployment](https://github.com/PhilipMathieu/access/actions/workflows/pages/pages-build-deployment/badge.svg?branch=main)](https://github.com/PhilipMathieu/access/actions/workflows/pages/pages-build-deployment)
# access

Walking access to conserved land in Maine, and how it differs for residents of disadvantaged census tracts.

**Results:** start with [results/v2/NOTE.md](results/v2/NOTE.md). The web map is in [docs/](docs/) (published at https://philipmathieu.github.io/access/).

In short (v2, December 2026):

- **Disadvantaged tracts:** residents of CEJST 2.0 disadvantaged tracts are less likely to live within a walk of permanently conserved land. Risk ratio (others over flagged) 1.339 at 10 minutes, 1.219 at 60 minutes.
- **Public parks:** adding them (PAD-US 4.1 open-access land and OpenStreetMap parks) removes the 10-minute gap and narrows the 60-minute one. Much of that access depends on land that isn't conserved.

## Documentation

- [results/v2/NOTE.md](results/v2/NOTE.md): plain-language write-up of the v2 results, limitations and data licences.
- [DATA_DICTIONARY.md](DATA_DICTIONARY.md): inputs, intermediate files, results and web-map tile columns.
- [HOW_ITS_MADE.md](HOW_ITS_MADE.md): methods, algorithms and design decisions.
- [DEVELOPMENT.md](DEVELOPMENT.md) and [TROUBLESHOOTING.md](TROUBLESHOOTING.md): working on the code.
- `results/S*/REPORT.md`: one report per refresh session, with its gates.

The `notebooks/` directory holds the original 2023 (v1) notebook sequence. It documents v1 and is not rerun for v2.

For questions, please contact Philip Mathieu (mathieu.p@northeastern.edu).

## Backlog

If you're curious about work in progress on this project, see [BACKLOG.md](BACKLOG.md).

## Visual Summary

```mermaid
graph TD
    MANIFEST["data/manifest.toml<br/>pinned inputs + SHA-256"]
    FETCH["fetch_inputs.py<br/>verify / fetch"]
    OSM["Geofabrik OSM extract"]
    CL["Maine Conserved Lands<br/>snapshot"]
    CENSUS["TIGER 2020 blocks<br/>P.L. 94-171 residents"]
    EQ["CEJST 2.0, EJI 2024"]
    PARKS["PAD-US 4.1 OA<br/>OSM parks"]
    WALK["walk_times.rebuild<br/>graph, snap, times, acres<br/>(min100)"]
    EJ["remerge_v2.py<br/>ejblocks + v2 results/grid"]
    HEX["hex_figures.py<br/>land crosswalk, H3 res 8/9"]
    EQC["equity_comparison.py<br/>layer comparison, density"]
    PS["park_sensitivity.py<br/>v2-padus, v2-padus-osm,<br/>permanence"]
    TILES["web_tiles.py<br/>docs/data/*.pmtiles"]
    MAP["docs/ web map"]

    MANIFEST --> FETCH
    FETCH --> OSM & CL & CENSUS & EQ & PARKS
    OSM --> WALK
    CL --> WALK
    CENSUS --> WALK
    WALK --> EJ
    CENSUS --> EJ
    EQ --> EJ
    EJ --> HEX
    EJ --> EQC
    EJ --> PS
    PARKS --> PS
    HEX --> TILES
    PS --> TILES
    EQC --> TILES
    TILES --> MAP
```

## Data Files

See **[DATA_DICTIONARY.md](DATA_DICTIONARY.md)**: the pinned inputs in `data/manifest.toml`, intermediate files under `data/`, committed results under `results/`, and the columns of every web-map tileset.

## Reproduce v2

Run from the repository root, in this order. Every script reads downloaded data, so each runs with `python -I`. Each stage reads the previous stage's files under `data/` (gitignored) and writes small summaries to `results/`.

```bash
# 1. Inputs: check and download everything pinned in data/manifest.toml
uv run python -I src/fetch_inputs.py verify
uv run python -I src/fetch_inputs.py fetch

# 2. Walk network and walk times (v2 headline: all components, snap to >= 100 nodes)
uv run python -I -m walk_times.rebuild polygon
uv run python -I -m walk_times.rebuild --retain-all graph
uv run python -I -m walk_times.rebuild --min-component-nodes 100 snap
uv run python -I -m walk_times.rebuild --min-component-nodes 100 times
uv run python -I -m walk_times.rebuild --min-component-nodes 100 acres

# 3. Blocks with equity flags, and the v2 results and grid
uv run python -I src/remerge_v2.py ejblocks
uv run python -I src/remerge_v2.py results

# 4. H3 hexes and figures
uv run python -I src/visualization/hex_figures.py crosswalk
uv run python -I src/visualization/hex_figures.py hexes
uv run python -I src/visualization/hex_figures.py figures

# 5. Equity-layer comparison and density adjustment
uv run python -I src/analysis/equity_comparison.py tables
uv run python -I src/analysis/equity_comparison.py figures

# 6. Park sources (S7e comparison; optional, see below)
uv run python -I src/analysis/park_sources.py --out results/S7e

# 7. Park sensitivity runs and the permanence table
uv run python -I src/analysis/park_sensitivity.py destinations
uv run python -I src/analysis/park_sensitivity.py times
uv run python -I src/analysis/park_sensitivity.py results
uv run python -I src/analysis/park_sensitivity.py delta
uv run python -I src/analysis/park_sensitivity.py figures
uv run python -I src/analysis/park_sensitivity.py permanence

# 8. Web-map tiles (needs tippecanoe and tile-join on PATH)
uv run python -I src/visualization/web_tiles.py all

# Tests
uv run pytest
```

Manual inputs and caveats:

- **Snapshots that can't be fetched again:** the conserved-lands snapshot and the Geofabrik extract are committed under `data/raw/` (manifest `refetchable = false`). PAD-US 4.1 Maine Fee and CEJST 1.0 also can't be fetched again: CEJST 1.0 is tracked at `archived/cejst-me.zip`, and the PAD-US snapshot and its metadata are attached to the GitHub release [`inputs-2026-12-06`](https://github.com/PhilipMathieu/access/releases/tag/inputs-2026-12-06).
- **Census residents:** these come from `fetch_inputs.py census`, which needs a Census API key in the environment. The pinned pull is in the manifest.
- **ParkServe:** step 6 compares park sources and reads TPL ParkServe, which tpl.org lets you download only by hand. Its licence forbids redistribution, so it is excluded from every result, tile and map. Steps 7 and 8 don't need it. Skip step 6 if you don't have the file. If you do run it, write to a scratch folder (for example `--out /tmp/park_sources`), not `results/S7e`: its output then contains ParkServe-derived content that must not be committed or published.
- **Reproducibility:** v2 `results.json`, `grid.json` and `grid.csv` are byte-identical on a rerun. So are the tilesets.

## Environment Setup

This project uses `uv` for Python environment and package management.

### Prerequisites

1. Install `uv` (if not already installed):
   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

2. Install Python 3.13 (if needed):
   ```bash
   uv python install 3.13
   ```

3. For the web tiles only: `brew install tippecanoe` (provides `tippecanoe` and `tile-join`).

### Setup

```bash
uv sync
```

### Census API Key

Only `fetch_inputs.py census` (a new 2020 P.L. 94-171 pull) needs a key. Request one at https://api.census.gov/data/key_signup.html and set `CENSUS_API_KEY` in your environment or in a `.env` file. Never commit it.

## Modules

| Package | Contents |
| --- | --- |
| `src/walk_times/` | `rebuild` (CLI), `network`, `snapping`, `multisource` (multi-source Dijkstra), `acres`, `access_groups` |
| `src/merging/` | `analysis` (ejblocks, equity assignment), `blocks`, `pub_access` (public-access mapping) |
| `src/analysis/` | `results` and `statistical` (2x2, RR, MANOVA), `equity_comparison`, `park_sources`, `park_sensitivity` |
| `src/h3_utils/` | block-to-hex crosswalk on land (`land`, `joins`), `rollup`, 2010–2020 `relationship` |
| `src/visualization/` | `hex_figures`, `reference_layers` (towns, water), `figures`, `web_tiles` |
| `src/config/` | defaults (4.5 km/h, trip times), pinned-input helpers (`inputs`), regions |

## Local Development

Serve the web map locally (PMTiles needs HTTP range requests, which Python's `http.server` doesn't support):

```bash
docs/serve.sh          # http://localhost:8000; uses http-server, or npx if it isn't installed
docs/serve.sh 8811     # another port
```
