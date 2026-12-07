# S8 report: publish on the branch

Session S8 of the access-analysis refresh, branch `refresh-v2`, 2026-12-07.

- **Status:** nothing was pushed or uploaded, and `main` was not touched.
- **Authorship:** the session subagent produced this text. The harness refused to let the subagent create this file, so the orchestrator wrote it.
- **Orchestrator checks:**
  - `uv run pytest` gives 328 passed.
  - `results/v2/results.json` still hashes to `ebe85880…`.
  - All 4 tilesets are present in `docs/data/`.
  - `results/v2/NOTE.md` is 1,771 words.

## Gates

| Gate | Result |
| --- | --- |
| `uv run pytest` | **328 passed**: 316 from before, plus 6 permanence tests and 6 in the new `tests/test_web_tiles.py` |
| v2 outputs byte-identical | **Pass.** `results.json` `ebe85880…`, `grid.json` `9c64f2ea…`, `grid.csv` `c81d13d9…` |
| Permanence check (`results/S8/permanence_check.json`) | **Pass**, 32 checks: <ul><li>the permanent shares and RRs equal the v2 grid;</li><li>permanent plus park-only equals the v2-padus-osm grid;</li><li>the totals reconcile.</li></ul> |
| Tiles reproducible | **Pass.** A second `web_tiles.py all` run gives byte-identical tilesets |
| Every committed file under 50 MB | **Pass.** The largest is `hexes.pmtiles` at 27.9 MiB |
| Browser console | **No page errors and no failed requests.** The only warnings come from the OpenFreeMap Positron basemap style |

## Final v1 → v2

RR is others ÷ flagged, for all residents and all conserved land.

| Version | Equity layer | RR 10 min | RR 60 min |
| --- | --- | --- | --- |
| v1 (published) | CEJST 1.0 `TC > 0` | 1.244 | 1.242 |
| **v2** | CEJST 2.0 `SN_C` | **1.339** (1.329–1.348) | **1.219** (1.217–1.221) |
| v2 | EJI `RPL_EJI > 0.6666` | 0.998 | 1.111 |
| v2-padus-osm (parks included) | CEJST 2.0 | 0.913 | 1.120 |
| v2-padus-osm | EJI `RPL_EJI > 0.6666` | 0.716 | 1.025 |

## Permanence (`results/v2/permanence.csv`)

These are CEJST 2.0 shares, flagged against other residents.

**At 10 minutes:**

| Access | Flagged | Other |
| --- | --- | --- |
| Permanent | 20.1% | 26.9% |
| Park only | **18.7%** | 8.5% |
| None | 61.2% | 64.6% |

**At 60 minutes:**

| Access | Flagged | Other |
| --- | --- | --- |
| Permanent | 75.3% | 91.7% |
| Park only | 8.7% | 2.3% |

**Flagged residents at 10 minutes, by town:**

| Town | Permanent | Park only |
| --- | --- | --- |
| Lewiston | 1.2% | 74.3% |
| Portland | 71.6% | 25.3% |
| Bangor | 54.0% | 0% |

## Tiles (`docs/data/`; details in `results/S8/tiles.json`)

| Tileset | Layers | Features | Size |
| --- | --- | --- | --- |
| `hexes.pmtiles` | `hex8` (z5–10), `hex9` (z11–12) | 65,847 / 420,332 (empty hexes dropped) | 27.89 MiB |
| `blocks.pmtiles` | `blocks` (z9–13) | 30,548 populated blocks | 26.18 MiB |
| `tracts.pmtiles` | `cejst2_tracts`, `eji_tracts` (z4–12) | 351 / 400 | 7.20 MiB |
| `conserved_lands.pmtiles` | `conserved_lands` (z4–13) | 12,849 | 11.70 MiB |

The v1 `cejst.pmtiles` and `disadvantaged_barplot.png` were removed.

## Screenshots (headless Chrome through Playwright, run as `uv run --no-project --with playwright`)

| File | What it shows |
| --- | --- |
| `results/S8/statewide_hex8.png` | Statewide res-8 hexes, the CEJST hatch, and conserved lands |
| `results/S8/portland_hex9.png` | Portland at zoom 12.2 with res-9 hexes |
| `results/S8/portland_hex9_popup.png` | The same view with a hex popup open |
| `results/S8/lewiston_hex9_conserved_only.png` | Lewiston with the parks toggle off |
| `results/S8/lewiston_hex9_parks_on.png` | Lewiston with the parks toggle on |
| `results/S8/print_lewiston_parks_on.png` | The print view, with its state passed through the URL |

## Deviations

- **MapLibre pinned to 5.24.1.** `maplibre-gl@latest` now resolves to a 6.x path that unpkg does not serve.
- **Deletions landed in the wrong commit.** The deletions of `cejst.pmtiles` and the barplot were already staged, so they went into `1fdcd50`.
- **Screenshot names** are descriptive rather than `screenshot_*.png`.
- **`docs/serve.sh` changed.** It uses `http-server` if installed, otherwise `npx --yes http-server`, and takes an optional port. Nothing was installed with brew.

## Commits

- `71c92d2` refresh S8: permanence measure (permanent, park-only and no access by equity layer and town)
- `1fdcd50` refresh S8: permanence counts written as exact integers
- `9beb4f6` refresh S8: web tiles (H3 res 8/9 hexes, blocks, tracts, conserved lands) and v2 map
- `8cde3a4` refresh S8: v2 note and docs aligned with the current pipeline
- (this report) refresh S8: session report

## Still to do before a push

1. **ParkServe content:** remove the ParkServe-derived S7e outputs from history (`additions_*.csv`, `coverage.csv`, `reach.csv`, `facts.json`, `park_sources_sp_lewiston.png`), or get TPL's consent.
2. **Large file in history:** the 91.4 MB Geofabrik pbf (`ed9f63b`). GitHub accepts it with a warning. Alternatives are Git LFS or a Release.
3. **NOTE link:** `docs/index.html` links to `results/v2/NOTE.md` on `main`, so the link breaks until the merge.
4. **Inputs that can't be fetched again:** archive CEJST 1.0 and the PAD-US Maine Fee snapshot somewhere durable.
5. **Stale docs:** `.cursor/project.md` and `.cursor/quick-reference.md` still describe deleted code.
6. **Mobile layout:** the legend panel is wide on small screens.
