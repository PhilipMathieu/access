# S2 report: method fixes on the tile data

Session S2 of the access-analysis refresh, branch `refresh-v2`, 2026-12-06. The session subagent produced this text. The orchestrator wrote it to this file because the harness blocked the subagent from creating it. The orchestrator also verified the gate independently: tests 76/76, v1-tiles byte-identical after a rerun, and the three variant RRs match the files.

## Result

| Gate | Expected | Got |
| --- | --- | --- |
| `results/v1-tiles/results.json` after refactor | byte-identical | **byte-identical** (`cmp` against a pre-edit copy, rerun after the final edits) |
| `results/v1/results.json` | byte-identical | byte-identical |
| v1.1a / v1.1b / v1.1 records | written at 10 and 60 min | written |
| `uv run pytest` | pass | **76 passed** (57 before + 19 new) |
| ruff / black on `src`, `tests` | clean | clean |

## Delta table

This is a population-weighted 2x2 on 2020 blocks, using CEJST 1.0 and TIGER 2020 `POP20` (total population 1,362,359). RR = P(access | not disadvantaged) / P(access | disadvantaged), with a 95% CI.

| Version | Flag / assignment | Walk | Disadv. pop | Disadv. with access | Others with access | RR (95% CI) |
| --- | --- | --- | --- | --- | --- | --- |
| v1 (published) | TC > 0 / ceil | 10 | 372,286 | 77,683 (20.9%) | 257,017 (26.0%) | 1.244 (1.235–1.253) |
| v1-tiles | TC > 0 / ceil | 10 | 372,286 | 74,321 (20.0%) | 258,265 (26.1%) | 1.307 (1.297–1.316) |
| v1.1a-tiles | SN_C / ceil | 10 | 382,774 | 74,684 (19.5%) | 257,902 (26.3%) | 1.349 (1.340–1.359) |
| v1.1b-tiles | TC > 0 / largest overlap | 10 | 371,597 | 73,826 (19.9%) | 258,760 (26.1%) | 1.315 (1.305–1.324) |
| **v1.1-tiles** | SN_C / largest overlap | 10 | 382,149 | 74,189 (19.4%) | 258,397 (26.4%) | **1.358 (1.348–1.368)** |
| v1 (published) | TC > 0 / ceil | 60 | 372,286 | 271,449 (72.9%) | 896,336 (90.5%) | 1.242 (1.239–1.244) |
| v1-tiles | TC > 0 / ceil | 60 | 372,286 | 274,602 (73.8%) | 902,977 (91.2%) | 1.236 (1.234–1.239) |
| v1.1a-tiles | SN_C / ceil | 60 | 382,774 | 282,561 (73.8%) | 895,018 (91.4%) | 1.238 (1.235–1.240) |
| v1.1b-tiles | TC > 0 / largest overlap | 60 | 371,597 | 273,913 (73.7%) | 903,666 (91.2%) | 1.237 (1.235–1.240) |
| **v1.1-tiles** | SN_C / largest overlap | 60 | 382,149 | 281,936 (73.8%) | 895,643 (91.4%) | **1.239 (1.236–1.241)** |

On the same data (v1-tiles → v1.1-tiles), the method changes move the RR by +0.051 at 10 minutes and +0.002 at 60 minutes. `SN_C` alone accounts for +0.042 at 10 minutes, and the overlap rule alone for +0.008.

## Block and resident switches (vs v1-tiles)

| Variant | Disadvantaged → not | Not → disadvantaged | Net disadvantaged pop |
| --- | --- | --- | --- |
| v1.1a (SN_C, ceil) | 0 blocks / 0 residents | 484 blocks / 10,488 residents | +10,488 |
| v1.1b (TC, overlap) | 17 blocks / 689 residents | 0 / 0 | −689 |
| v1.1 (SN_C, overlap) | 15 blocks / 625 residents | 484 blocks / 10,488 residents | +9,863 |

- **Where the `SN_C` switches come from:** all of them are blocks in the 5 tracts with `SN_C = 1` and `TC = 0`. No tract has `TC > 0` without `SN_C`.
- **Why v1.1 has 2 fewer overlap switches than v1.1b:** 2 of v1.1b's 17 (64 residents) don't happen in v1.1, because there the largest-overlap tract is one of the `SN_C`-only tracts.
- **`results/v1.1-tiles/block_changes.csv`:** lists only the 499 blocks whose flag differs from v1-tiles. Columns: `GEOID20`, `P1_001N` (TIGER `POP20`), `DISADV_OLD`, `DISADV_NEW`.

**How often the tie rules fire in Maine data:**

- 94 of 47,138 blocks overlap more than one 2010 tract.
- 18 of those tie on `AREALAND_INT`. All 18 are all-water blocks, and the water-area fallback decides every one.
- "Flagged wins" never fires on Maine data; the tests cover it.

## Actions

1. **`src/merging/analysis.py`:**
   - `tract_disadvantaged(tracts, flag)`: `TC > 0` or `SN_C == 1`; NaN counts as not disadvantaged.
   - `cejst_to_blocks(cejst, relationships, flag, assignment)`: a pure function.
   - `process_cejst_data(..., flag="TC", assignment="ceil_weighted")` returns `TC`, `CC` and the boolean `DISADV`, indexed by `GEOID20`.
   - `ceil_weighted` keeps the original `w_avg` path.
   - `largest_overlap` sums `AREALAND_INT`/`AREAWATER_INT` per (GEOID20, 2010 tract) and sorts by land, then land+water, then flag (all descending), then `GEOID10` ascending.
   - `create_ejblocks` passes `flag` and `assignment` through.
2. **`src/analysis/statistical.py`** is now the single 2x2 path. It holds `summarize_2x2`, `population_2x2`, `access_2x2_results` and `summarize_manova`.
3. **New `src/analysis/results.py`:**
   - `sha256` and `input_record`.
   - `build_record`, which keeps the v1-tiles key order with optional extras after `results`.
   - `write_record`, which writes to `results/<version>/results.json`.
   - `ejblocks_record`: the pipeline path, with the 2x2 at 10 and 60 minutes plus MANOVA.
4. **`src/baseline_from_tiles.py`** uses these modules and adds `--flag`, `--assignment`, `--version`, `--description` and `--block-changes`. With the defaults it gives byte-identical output.
5. **`src/run_pipeline.py`** adds `--results-version`, `--equity-flag` and `--assignment`. Step 3 writes the results record, and step 5 is untouched. A smoke test of `ejblocks_record` on the tile frame matched v1-tiles exactly, and the MANOVA ran on all 47,138 blocks.
6. **Tests:**
   - `tests/test_equity_assignment.py` (12 tests) covers the flags, the sliver effect, the default matching a verbatim copy of the old code, the overlap tie rules, row-order independence, and invalid options.
   - `tests/test_analysis.py` gains 7 tests. Among them, RR/CI/OR/χ² are checked against a hand-computed 30/70 vs 20/80 table (RR 1.5, CI 0.9160–2.4564, χ² 8/3).

The variants were all produced with `uv run python -I src/baseline_from_tiles.py tiles --tiger data/raw/tiger2020/2026-12-06/tl_2020_23_tabblock20.zip`, plus these flags (each run also had a `--description`):

| Variant | Extra flags |
| --- | --- |
| v1.1a | `--flag SN_C --version v1.1a-tiles` |
| v1.1b | `--assignment largest_overlap --version v1.1b-tiles` |
| v1.1 | `--flag SN_C --assignment largest_overlap --version v1.1-tiles --block-changes results/v1.1-tiles/block_changes.csv` |

## Checksums (SHA-256)

| File | SHA-256 |
| --- | --- |
| `results/v1-tiles/results.json` | `e67d0915e99c62583cb6fcbbbfada1b83d0a587bcad81909a62f716536655823` (unchanged) |
| `results/v1/results.json` | `915c2ca12eb0b61c5060b9c1aafb5f1c787f2f57a33db1882fea7c3311c88c41` (unchanged) |
| `results/v1.1a-tiles/results.json` | `092bbe8f3d31da1b41f215107fd348b13cef5f8e75a336cfa88a6becf771fcde` |
| `results/v1.1b-tiles/results.json` | `53f76fa6752dbeae18fa3e833eab9c4c5d62c504198c0f6bfbf7fbcaf8fa1255` |
| `results/v1.1-tiles/results.json` | `216e828e99c2987da074bbce32aa4657d077518e89250b5b6e7b1f47de5c1001` |
| `results/v1.1-tiles/block_changes.csv` | `32d91cd95c899cfbc1a48b669aa75065d907f192f33149f2c2477f7a521b3104` |

## Deviations

- **Final tie-break:** the lowest `GEOID10` wins after "flagged wins", so results don't depend on row order. It never fires on Maine data.
- **Flag column name:** `DISADV`, not `disadvantaged`. It has to fit the 10-character shapefile field limit.
- **No MANOVA in the tile records:** only the pipeline writer adds `manova`, as an extra key.
- **Method stored as text:** in the tile records, `method.equity_flag` names the flag and assignment as text. The pipeline record adds structured `flag` and `assignment` keys.
- **Extra pipeline flags:** `run_pipeline.py` also got `--equity-flag` and `--assignment`, so S5 can produce v2a and v2 from one entry point.
- **`block_changes.csv`:** lists only the changed blocks (499 rows).
- **This report:** returned as text and committed by the orchestrator.

## Open questions and notes for later sessions

- **Figures (S5/S7):** `visualization/figures.py` still defaults to `disadvantage_col="TC"`. It should use `DISADV`.
- **Webmap (S8):** the hatching and popups in `docs/js/map.js` key on `TC`.
- **CEJST path (S3):** `run_pipeline.py` still reads `data/cejst-me.zip`. `cejst_to_blocks` is the natural place to add a 2020-tract source.
- **MANOVA regressor:** the pipeline MANOVA uses the 0/1 `DISADV` flag, not the `TC` count that notebook 4 used. This needs confirming for v2.
- **`converters=` warning:** the pyogrio warning on the CEJST read is still there. It is S3's to fix.

## Commits

- 2775b19 refresh S2: SN_C flag and largest-overlap assignment options
- 427b0f7 refresh S2: one 2x2 path in analysis.statistical and a results writer
- 140e766 refresh S2: v1.1-tiles decomposition results
- (this report) refresh S2: session report
