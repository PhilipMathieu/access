# Troubleshooting Guide

This guide covers common problems when running the v2 pipeline (see [README.md, "Reproduce v2"](README.md#reproduce-v2)) and the web map.

## Table of Contents

1. [Inputs](#inputs)
2. [Pipeline stages](#pipeline-stages)
3. [Gates and reproducibility](#gates-and-reproducibility)
4. [Web map and tiles](#web-map-and-tiles)
5. [Error classes](#error-classes)
6. [Getting help](#getting-help)

---

## Inputs

### `fetch_inputs.py verify` reports a missing or mismatched file

**Cause:** A pinned input in `data/manifest.toml` is missing under `data/raw/`, or its size or SHA-256 differs.

**Solution:**
1. Run `uv run python -I src/fetch_inputs.py fetch` to download the missing entries that can be fetched again.
2. Some entries have `refetchable = false`: the conserved-lands snapshot, the Geofabrik extract, CEJST 1.0, PAD-US Maine Fee and ParkServe. Their sources have changed or block automated clients. The conserved-lands snapshot and the Geofabrik extract are committed under `data/raw/`. The others must be restored from an archive.
3. Never edit a hash in the manifest to make `verify` pass. A new snapshot (`fetch_inputs.py conserved-lands` or `census`) gets a new dated entry, which changes the results.

### Census pull needs an API key

Only `fetch_inputs.py census` calls the Census API. It reads `CENSUS_API_KEY` from the environment. The pinned pull already in the manifest needs no key.

### ParkServe

TPL ParkServe is used only in the S7e park-source comparison (`park_sources.py`), and you must download it by hand. Its licence forbids redistribution, so it is never used in results, tiles or the map. If you don't have it, skip `park_sources.py`: nothing downstream needs it.

---

## Pipeline stages

Each stage reads the files the previous stage wrote under `data/`. A `FileNotFoundError` usually means an earlier stage hasn't run. The order is:

`fetch_inputs` → `walk_times.rebuild` (polygon, graph, snap, times, acres) → `remerge_v2.py` (ejblocks, results) → `hex_figures.py` (crosswalk, hexes, figures) → `equity_comparison.py` → `park_sensitivity.py` (destinations, times, results, delta, figures, permanence) → `web_tiles.py`.

### Walk times are read from the wrong directory

The v2 headline uses the all-components graph, with blocks and parcels snapped to components of at least 100 nodes. Build the graph with `--retain-all` and run `snap`, `times` and `acres` with `--min-component-nodes 100`. Options go **before** the stage name:

```bash
uv run python -I -m walk_times.rebuild --min-component-nodes 100 times
```

Outputs go to `data/walk_times/2026-12-06-min100/`.

### Running out of memory or time

- The statewide walk graph needs several GB of RAM.
- `times` runs one multi-source Dijkstra per access group, which takes minutes, not hours.
- `times --reuse DIR` copies unchanged group columns from an earlier run on the same graph.
- Close other heavy processes before `graph` and `snap`.

### `ModuleNotFoundError` for a project module

Run through `uv run`, from the repository root. With `python -I` the `src/` path comes from the installed project, so run `uv sync` first.

---

## Gates and reproducibility

Most stages check their own output and exit non-zero if a check fails. They write the result under `results/S<n>/` (for example `gate.json`, `v2_check.json` or `permanence_check.json`).

- **v2 changed:** `results/v2/results.json`, `grid.json` and `grid.csv` should be byte-identical on a rerun. Compare with `shasum -a 256`. A difference means an input or the code changed. Find which input with `fetch_inputs.py verify`.
- **"lose access" errors:** these come from `park_sensitivity.py` or `web_tiles.py`. Adding parks can only shorten walks, so this error means the parks walk times are out of step with the v2 walk times. Rerun `park_sensitivity.py times`.
- **Resident totals:** every table must sum to 1,362,359 residents (252,274 under 18). A different total means the census pull or the block crosswalk changed.

---

## Web map and tiles

### The map is blank or the tiles don't load

1. Serve `docs/` with `docs/serve.sh`, not by opening the file directly or with `python -m http.server`. PMTiles needs HTTP range requests (`206 Partial Content`). Check with:
   ```bash
   curl -s -D - -o /dev/null -H "Range: bytes=0-126" http://localhost:8000/data/hexes.pmtiles | head -1
   ```
2. If `serve.sh` says the port is in use, pass another one: `docs/serve.sh 8811`.
3. Open the browser console. Layer errors appear as `Map error: ...` and name the layer.
4. The tilesets the map expects are `hexes`, `blocks`, `tracts` and `conserved_lands` in `docs/data/`. The old `cejst.pmtiles` was removed.

### `web_tiles.py tiles` fails

- `tippecanoe` and `tile-join` must be on `PATH` (`brew install tippecanoe`).
- The script stops if a tileset exceeds 50 MB. Reduce the zoom range for that layer in `LAYER_OPTIONS` rather than committing a larger file.
- Run `layers` before `tiles`. The layer files are at fixed paths under `data/tiles/2026-12-06/`.

### The parks toggle seems to do nothing

The toggle switches hex colours from `acc10`/`acc60` to `acc10_parks`/`acc60_parks`. In most of rural Maine the two are the same, so the difference shows in towns. Lewiston is a good test.

---

## Error classes

`src/exceptions.py` defines `DataError`, `ValidationError`, `ConfigurationError`, `NetworkError`, `CensusAPIError`, `ProcessingError` and `GraphError`. They are raised mainly by the legacy v1 tooling (`run_pipeline.py`, `update_data_sources.py`, `download_graphs.py`) and by the validation helpers in `src/utils/validation.py`. The v2 stage scripts stop with a message (`SystemExit`) that names the failed check.

- **ValidationError (missing columns):** compare the file with the schemas in `DATA_DICTIONARY.md`. Usually it was written by an older stage.
- **NetworkError / CensusAPIError:** retry later. Downloads use exponential backoff (`src/utils/retry.py`).

---

## Getting help

1. Read the stage's own summary under `results/S<n>/` and the session's `REPORT.md`.
2. Check `README.md` (commands), `DATA_DICTIONARY.md` (files and columns) and `DEVELOPMENT.md` (conventions).
3. Contact Philip Mathieu (mathieu.p@northeastern.edu).

**Last Updated:** 2026-12-07
