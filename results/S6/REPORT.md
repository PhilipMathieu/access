# S6 report: port the H3 crosswalk

Session S6 of the access-analysis refresh, 2026-12-06. The work was done in an isolated worktree on branch `worktree-agent-ad37916c576e57d44`, fast-forwarded to `refresh-v2` at dd78f65 before starting. It is code only, tested on synthetic fixtures; no `data/` was read or written.

The session subagent produced this text. The orchestrator wrote it to this file because the harness blocked the subagent from creating it. The orchestrator also reran the checks: 82/82 tests pass in the worktree, h3 4.5.1.

## Result

| Gate | Result |
| --- | --- |
| Each block's fractions sum to 1 (±1e-9) | Pass at res 8 and 9. Max error 4e-16 on the fixtures and 7e-16 on 47,138 synthetic blocks |
| The thin block gets the cell that vertex sampling misses | Pass. Res-9 cell `892a340905bffff` gets 7.3% of the thin block; the old method gives it none and misses 7 of that block's 9 cells |
| Rollup reproduces the block 2x2 (±1 person) | Pass for `AC_10_bool` and `AC_30_bool` against `TC_bool` at res 8 and 9, to within 1e-6 people |
| Step 5 runs end to end on the fixtures | Pass. It writes `tl_2020_23_tabblock20_h3_{8,9}.parquet` |
| `uv run pytest` | 82 passed (57 + 25 new). ruff, black, isort and mypy are clean |

## Actions

1. **Dependencies:** `h3==4.5.1` is pinned exactly, `h3pandas` is removed, and the unused `h3pandas.*` and `cenpy.*` mypy overrides are dropped. The `cenpy` dependency stays, since removing it was out of scope.
2. **Crosswalk** (`src/h3_utils/relationship.py`):
   - Candidate cells come from `h3.geo_to_h3shape`, then `h3.h3shape_to_cells_experimental(shape, res, contain="overlap")`.
   - Hexes are built with `h3.cell_to_boundary`.
   - A vectorized `shapely.intersection` and `area` runs in EPSG:26919.
   - Fraction = intersection area / block area. Slivers at or below 1e-9 are dropped and each block is renormalized to 1.
   - It raises an error if a block is left with no cell.
   - Output columns: `GEOID20`, `h3id`, `res`, `area_fraction` and `pop_fraction`.
   - `generate_h3_crosswalks` writes `tl_2020_{fips}_tabblock20_h3_{res}.parquet`.
3. **Rollup** (`src/h3_utils/rollup.py`):
   - Counts are split by fraction and summed: `P1_001N`, `POP_U18` (from `P3_001N`), `{flag}_pop`, `disadvantaged_pop` and `{flag}_pop_disadv`.
   - It reports shares plus population-weighted means.
   - Hexes with no residents get NaN.
   - Output is a GeoDataFrame indexed by `h3id`, in EPSG:4326.
4. **Pipeline step 5:**
   - It calls `generate_h3_crosswalks` for `DEFAULT_H3_RESOLUTIONS_MAP`.
   - Two import lines in `run_pipeline.py` changed.
   - `run_pipeline.sh` step 5 was updated, which also fixes a `../data` path bug.
5. **Config:**
   - `DEFAULT_H3_RESOLUTIONS_MAP = [8, 9]` and `DEFAULT_EQUAL_AREA_CRS = "EPSG:26919"` are added.
   - `DEFAULT_H3_RESOLUTION_POPULATION` is removed.
   - `DEFAULT_CRS` is unchanged.
6. **Legacy code:**
   - `src/h3utils.py` and `src/h3_utils/h3j.py` are deleted, including the H3J schema.
   - `joins.py` is updated to the parquet crosswalk and the rollup output.
   - The README H3 snippet is updated.
7. **Fixtures and tests:**
   - The fixtures are 7 blocks near Portland, ME: regular, a 1.5 km × 10 m strip, a MultiPolygon, a block with a hole and the block filling it, zero-population water, and large.
   - `tests/test_h3.py` has 25 tests.
   - The end-to-end test stubs out `load_dotenv`, so no `.env` is read.

## Fixture numbers

| | res 8 | res 9 |
| --- | --- | --- |
| Block–cell pairs (7 blocks) | 47 | 178 |
| Max deviation from 1 before renormalizing | 1.3e-11 | 7.2e-12 |
| Slivers dropped | 0 | 0 |

## Runtime estimate for all of Maine

The benchmark used 47,138 synthetic 300-vertex polygons over Maine's extent, with lognormal areas (median 0.15 km², mean 1.97 km²).

| | res 8 | res 9 |
| --- | --- | --- |
| Time | 41.5 s | 81.0 s |
| Block–cell pairs | 320,410 | 1,451,384 |
| Cells | 129,383 | 772,791 |
| Max deviation from 1 before renormalizing | 1.8e-9 | 2.2e-8 |
| Slivers dropped | 80 | 425 |

Expect 2–5 minutes for both resolutions on real TIGER blocks.

## Lock diff

`h3` moved from 4.3.1 to 4.5.1 and `h3pandas` 0.3.0 was removed. No other package moved.

## Notebooks that now break (left for S7)

| Notebook | Why it breaks |
| --- | --- |
| `6 h3` | `from h3 import h3`, `geo_to_h3`, h3pandas accessors |
| `6b h3 relationship file` | same as `6`, plus `import h3pandas` |
| `6c hex joins` | `from h3utils import *` (file deleted) |
| `6d h3j` | `h3utils.h3_to_h3t` (deleted) |
| `0e portland_greenspace_h3` | `import h3pandas`, `.h3.polyfill_resample` |

`6` and `6b` already failed on h3 4.3.1.

## API choices

- **`geo_to_h3shape`:** handles lng/lat order, holes and multipolygons. It was checked against the h3-py 4.5.1 docs. It is still experimental, which is why h3 is pinned exactly.
- **Shapely on known pairs:** h3 already supplies the candidate (block, cell) pairs, so no spatial index is needed. `make_valid` is applied to the inputs.
- **Hex edges:** drawn as straight segments in UTM. They differ from H3's own edges by millimetres, which is negligible.

## Deviations

- **Worktree base:** it started from `main` (c32ac1f) and was fast-forwarded to dd78f65.
- **`run_pipeline.py`:** two import lines changed in addition to the step-5 block.
- **Other callers updated:** `run_pipeline.sh` and the README snippet.
- **`jsonschema`:** kept, although it is now unused in `src`.
- **The `DEFAULT_EQUAL_AREA_CRS` constant:** EPSG:26919 is conformal, not equal-area. The area error is under about 0.1% over Maine, and it cancels within a block's fractions.
- **Runtime:** estimated from synthetic polygons, not TIGER blocks.
- **This report:** written by the orchestrator, as noted at the top.

## Open questions

1. **S7 rollup inputs:** pass S2's `DISADV` flag and the cumulative `AC_*_bool` columns.
2. **Several equity layers:** call `rollup` once per layer, or pass the extra flags in `flag_cols`.
3. **Step 5 input format:** it reads raw TIGER `tl_2020_23_tabblock20.zip`. `read_blocks` also accepts GeoParquet.

## Commits

- 1d50558 refresh S6: pin h3==4.5.1 and drop h3pandas
- 44e152f refresh S6: port H3 crosswalk to h3 v4 with overlap containment
