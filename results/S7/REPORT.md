# S7 report: hex rollup, figures and sensitivity check

Session S7 of the access-analysis refresh, branch `refresh-v2`, 2026-12-06.

The session subagent produced this text. The harness blocked the subagent from creating this file, so the orchestrator wrote it.

The orchestrator also checked the session's output:

- `uv run pytest`: 202 passed.
- All 12 figure files and their README are present.
- Three of the figures were inspected by eye: the statewide access map, the RR plot and the Portland inset. The Portland inset shows the water problem described under open question 1.

**Inputs:**

| Input | Version |
| --- | --- |
| `data/ejblocks/2026-12-06/ejblocks.parquet` | `14a4f4ea…` |
| `results/v2/results.json` | `ebe85880…` |
| `results/v2/grid.csv` | |
| TIGER 2020 blocks | |
| h3 | 4.5.1 |

## Result

| Gate | Expected | Got |
| --- | --- | --- |
| Hex counts reproduce the block 2x2 of `results/v2/results.json` at 10 and 60 min | within 1 person per cell, at res 8 and 9 | **Pass.** The largest difference is 0 in every cell |
| The same check for the 3 EJI layers against `grid.csv` (extra) | within 1 person | Pass, largest difference 0 |
| Block 2x2 from `MIN_all_land_min100 <= t` equals the recorded 2x2 | identical | identical |
| `uv run pytest` | pass | **202 passed** (182 + 28 new − 8 deleted) |
| Reproducible | | A second `hexes` run gave byte-identical parquets |

Details: `results/S7/gate.json`, `hexes.json` and `crosswalk.json`.

## Actions

1. **Crosswalks on real blocks.** Output goes to `data/blocks/tl_2020_23_tabblock20_h3_{8,9}.parquet` (gitignored).
2. **Crosswalk fix in S6's code.** On real blocks, h3 4.5.1's experimental `contain="overlap"` mode misses an edge cell for 4 blocks at res 8 and 22 at res 9. Their raw cell fractions summed to as little as 0.672, and S6's renormalization hid the gap.
   - `build_crosswalk` now adds a block's ring-1 neighbour cells when its raw sum misses 1 by more than 1e-6.
   - It reports `n_blocks_repaired` and `max_raw_deviation_overlap`.
   - A regression test covers the repair.
   - The repair only moves residents between hexes, so the 2x2 is unaffected.
3. **Hex tables:** `data/hexes/2026-12-06/hexes_res{8,9}.parquet` (EPSG:4326). They hold:
   - population and under-18;
   - `access_{t}_pop`, `access_{t}_share` and `access_{t}_pop_disadv` for t from 5 to 60 minutes. A missing walk time counts as no access, never as 0 minutes;
   - for CEJST 2.0, `disadvantaged_pop`, `disadvantaged_share` and `disadvantaged_hex` (share > 0.5);
   - `walk_min_mean` over residents with land within 60 min, plus `no_access_60_share`;
   - the same flag columns for each EJI layer.
4. **Module:** `src/visualization/hex_figures.py`, with the stages `crosswalk`, `hexes` and `figures`. Run each with `uv run python -I src/visualization/hex_figures.py <stage>`.
5. **Pipeline step 1:** in `run_pipeline.py` and `run_pipeline.sh` it now stops with a message pointing to `walk_times.rebuild` and `remerge_v2.py`. The README snippet is updated.
6. **Tests:** 26 new in `tests/test_hex_figures.py`. They cover the missing-time rule, cumulative access, the > 50% rule (exactly 50% is not flagged), empty hexes, a hand-checked hex-classified 2x2, and 2x2 reconstruction on fixtures. Two more in `tests/test_h3.py` cover the repair.

## Crosswalk stats

| | res 8 | res 9 |
| --- | --- | --- |
| Runtime | 15.2 s | 37.4 s |
| Block–cell pairs | 315,465 | 1,273,225 |
| Cells (with residents) | 116,755 (66,269) | 812,316 (425,436) |
| Max raw deviation before the repair | 0.328 | 0.219 |
| Blocks repaired | 4 | 22 |
| Max raw deviation after the repair | 5.2e-8 | 5.7e-11 |
| Slivers dropped | 11 | 94 |
| SHA-256 | `f2ad9bd5ba9d6fac3338b4f0b6720b316c3ffe78c815099d9c0830713c45a6d2` | `f894dc70094e8a390cd0cf26047357190412d85f9a0ed7b995021dd2945171ab` |

| Hex table | SHA-256 |
| --- | --- |
| `hexes_res8.parquet` | `83ca17b8c678a284e0643d92919d96fac530138433a4cc4626e3bbbdedb75757` |
| `hexes_res9.parquet` | `33cb18221f3194afb358f3e115f25785d639902f98c699454aa2392fcb2421b8` |

## Gate table (CEJST 2.0, all land, min100)

| Walk | Cell | Block | Hex res 8 | Hex res 9 |
| --- | --- | --- | --- | --- |
| 10 | Disadvantaged, access | 81,656 | 81,656 | 81,656 |
| 10 | Disadvantaged, no access | 325,143 | 325,143 | 325,143 |
| 10 | Other, access | 256,768 | 256,768 | 256,768 |
| 10 | Other, no access | 698,792 | 698,792 | 698,792 |
| 60 | Disadvantaged, access | 306,143 | 306,143 | 306,143 |
| 60 | Disadvantaged, no access | 100,656 | 100,656 | 100,656 |
| 60 | Other, access | 876,510 | 876,510 | 876,510 |
| 60 | Other, no access | 79,050 | 79,050 | 79,050 |

## Hex-classified 2x2 (descriptive, not a gate)

Here every resident takes their hex's > 50% flag and keeps their own block's access.

| Res | Walk | Residents in flagged hexes | Share with access | Other residents | Share with access | RR (95% CI) | Block RR |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 8 | 10 | 405,112 | 19.4% | 957,247 | 27.1% | 1.399 (1.389–1.409) | 1.339 |
| 8 | 60 | 405,113 | 75.2% | 957,246 | 91.7% | 1.220 (1.218–1.223) | 1.219 |
| 9 | 10 | 406,384 | 20.0% | 955,975 | 26.9% | 1.343 (1.334–1.352) | 1.339 |
| 9 | 60 | 406,385 | 75.2% | 955,974 | 91.7% | 1.219 (1.217–1.222) | 1.219 |

The EJI layers at 10 / 60 min:

| Layer | Res 8 | Res 9 | Block |
| --- | --- | --- | --- |
| `RPL_EJI > 0.6666` | 1.037 / 1.110 | 1.022 / 1.109 | 0.998 / 1.111 |
| `RPL_SER > 0.6666` | 0.482 / 0.897 | 0.489 / 0.895 | 0.490 / 0.895 |
| `RPL_EJI ≥ 0.75` | 1.350 / 1.186 | 1.144 / 1.153 | 1.111 / 1.155 |

At res 9 the hex flag almost reproduces the block result. At res 8 it inflates the 10-minute RR, for example from 1.339 to 1.399 for CEJST 2.0, because coarse hexes on tract edges reassign mixed populations. This is the modifiable-areal-unit effect. The block RR stays the headline.

## Figures (`results/v2/figures/`)

| File | Description |
| --- | --- |
| `hex_res8_access10.{png,svg}` | Statewide, res 8: share of residents within 10 min |
| `hex_res8_disadvantaged_cejst2.{png,svg}` | Statewide, res 8: CEJST 2.0 disadvantaged share; hexes above 50% outlined in orange |
| `hex_res8_walk_minutes.{png,svg}` | Statewide, res 8: mean walk minutes among residents with land within 60 min; hatched where none. 13.2% of residents have no land within 60 min |
| `hex_res9_access10_{portland,lewiston_auburn,bangor}.png` | City insets, res 9: share within 10 min, disadvantaged hexes outlined |
| `rr_versions_and_grid.{png,svg}` | RR with 95% CIs at 10 and 60 min: the delta-table versions, then the v2 grid |

**Styling:**

- One `Blues` ramp, starting at 15%.
- Orange outlines for disadvantaged hexes.
- Blue for 10 min and orange for 60 in the RR plot.
- No basemap downloads.
- Data dates are noted on every map.

## Deleted files

| File | Why |
| --- | --- |
| `notebooks/0e`, `6`, `6b`, `6c`, `6d` | depend on h3pandas, the h3 v3 API, or `src/h3utils.py` (S6 list) |
| `notebooks/1a`, `1b`, `1b_walk_times_blocks_executed` | the old per-block and per-tract walk-time path and its outputs |
| `src/walk_times/calculate.py`, `algorithms.py` | the old `bounded_dijkstra`, which has the parallel-edge bug found in S4; nothing on the current path imports it |
| `src/find_centroids.py`, `src/process_updated_data.py` | replaced by `walk_times.snapping`; no callers |
| `tests/test_walk_times.py::TestCalculate` (8 tests) | tested the deleted code |

**Kept:**

- notebooks `2`–`5`, the v1 record;
- notebooks `0a`–`0d`, which are exploratory;
- `walk_times/graph_utils.py`.

## Deviations

- **S6's crosswalk code was changed** to add the repair.
- **More legacy files deleted than the brief named;** they are listed above.
- **The hex tables keep empty cells.** S8 may drop them before building tiles.
- **No under-18 access counts.** The hex tables carry `POP_U18`, but not access counts for under-18s.
- **Rounding in the hex-classified 2x2.** Row totals can differ by 1 person.
- **Old references left for S8.** Several docs and `.cursor/*.md` files still mention the deleted modules.
- **`results/S4/crosscheck_bounded_dijkstra.py` no longer runs.** It is kept as S4's record.
- **mypy:** 19 existing errors remain in files S7 did not touch.
- **This report** was written by the orchestrator.

## Open questions

1. **Population drawn over water.** Blocks include water, so residents are spread over the sea and lakes. This is visible in the Portland inset, where the harbour and bay appear as populated hexes. Clipping blocks to land before the crosswalk would fix the maps without changing the 2x2.
2. **The res-8 hex-classified RR (1.399).** Report it only as a labelled sensitivity result?
3. **Inset frames.** They are fixed lon/lat boxes. Should they use municipal boundaries instead (a new input)?
4. **Report the h3 overlap issue upstream?**
5. **`walk_times/graph_utils.py`.** Only its own tests use it. Delete it?

## Commits

- `bb8805f` refresh S7: hex tables, hex 2x2 check and figures module; retire legacy walk-time code
- `3b4de70` refresh S7: crosswalk stats, hex gate, hex-classified 2x2 and v2 figures
- (this report) refresh S7: session report
