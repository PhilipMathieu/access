# S5 report: re-merge and re-test

Session S5 of the access-analysis refresh, branch `refresh-v2`, 2026-12-06. It applies the user's Dec 6 decisions (plan decision 10).

The session subagent produced this text. The orchestrator wrote it to this file because the harness blocked the subagent from creating it.

The orchestrator then checked the outcome itself:

- `uv run pytest`: 174 passed
- v1-tiles is byte-identical after a rerun
- the v2a, v2-largest and v2 RRs and totals were read back from the records
- `grid.csv` has 24 rows

## Result

| Gate | Expected | Got |
| --- | --- | --- |
| Population in every record | 1,362,359 (under 18: 252,274) | **yes**, in v2a, v2, v2-largest and all 12 grid cells |
| Grid complete | 24 2x2s | **12 cells, 24 2x2s**, MANOVA in the 6 all-residents cells |
| `results/v1-tiles/results.json` | byte-identical | **byte-identical** |
| `uv run pytest` | pass | **174 passed** (167 + 7 new) |
| `fetch_inputs.py verify` | pass | 9/9 |
| Reproducible | | a second run of `ejblocks` and `results` gave byte-identical files |

**Headline (v2):** CEJST 2.0 `SN_C`, largest overlap, all conserved land, all network components. RR **1.296 (1.287–1.305)** at 10 minutes and 1.189 (1.187–1.192) at 60. **Read this together with the island finding below.**

## Delta table

| Version | Equity / method | Graph | Walk | Disadv. pop | Disadv. with access | Others with access | All with access | RR (95% CI) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1 (published) | CEJST 1.0 TC>0, ceil | 2023 | 10 | 372,286 | 20.9% | 26.0% | 24.57% | 1.244 (1.235–1.253) |
| v1-tiles | same | Nov 2025 tiles | 10 | 372,286 | 20.0% | 26.1% | 24.41% | 1.307 (1.297–1.316) |
| v1.1-tiles | CEJST 1.0 SN_C, overlap | Nov 2025 tiles | 10 | 382,149 | 19.4% | 26.4% | 24.41% | 1.358 (1.348–1.368) |
| **v2a** | CEJST 1.0 TC>0, ceil | 2026, largest comp. | 10 | 372,286 | 20.0% | 26.8% | 24.93% | **1.338 (1.328–1.348)** |
| **v2-largest** | CEJST 2.0 SN_C, overlap | 2026, largest comp. | 10 | 406,799 | 20.1% | 27.0% | 24.93% | **1.345 (1.335–1.354)** |
| **v2** | CEJST 2.0 SN_C, overlap | 2026, all comp. | 10 | 406,799 | 19.7% | 25.5% | 23.77% | **1.296 (1.287–1.305)** |
| v1 (published) | | 2023 | 60 | 372,286 | 72.9% | 90.5% | 85.72% | 1.242 (1.239–1.244) |
| v1-tiles | | Nov 2025 tiles | 60 | 372,286 | 73.8% | 91.2% | 86.44% | 1.236 (1.234–1.239) |
| v1.1-tiles | | Nov 2025 tiles | 60 | 382,149 | 73.8% | 91.4% | 86.44% | 1.239 (1.236–1.241) |
| **v2a** | | 2026, largest | 60 | 372,286 | 74.2% | 91.6% | 86.81% | **1.235 (1.232–1.237)** |
| **v2-largest** | | 2026, largest | 60 | 406,799 | 75.3% | 91.7% | 86.81% | **1.219 (1.217–1.221)** |
| **v2** | | 2026, all comp. | 60 | 406,799 | 73.9% | 87.9% | 83.74% | **1.189 (1.187–1.192)** |

What each step changes, as RR at 10 minutes (60 minutes in brackets):

- **v1 → v1-tiles:** Nov 2025 walk times. +0.063 (−0.006).
- **v1-tiles → v1.1-tiles:** method only. +0.051 (+0.002).
- **v1-tiles → v2a:** data only (OSM 2026-12-05, conserved lands 2026-12-04, re-snapping, the parallel-edge fix). +0.031 (−0.001).
- **v2a → v2-largest:** +0.007 (−0.016). It splits into the method, +0.053, and the switch from CEJST 1.0 to 2.0, −0.046. The method part comes from an ad hoc run (CEJST 1.0 `SN_C` overlap on the new data: RR 1.391); no record was written.
- **v2-largest → v2:** the island rule. −0.049 (−0.030). It is mostly network fragments, not islands; see below. Snapping only to components of 100 or more nodes would give RR 1.339 at 10 minutes and 1.219 at 60, a −0.006 change from v2-largest.

## Island effect

The all-components graph has 385,140 nodes in 4,469 weakly connected components. The largest has 367,595 nodes, the same as S4's whole graph. Of the components:

- 3,646 have 2 nodes
- 4,341 have 10 nodes or fewer
- 13 have 100 nodes or more

Snapping comparison:

| Snapping | Largest component (S4) | All components (S5) |
| --- | --- | --- |
| Blocks > 500 m | 11,488 (205,409 residents) | 10,789 (193,148) |
| Blocks > 1,000 m | 3,118 (28,569) | 2,500 (22,314) |
| Block snap median / p99 | 217 m / 3,976 m | 207 m / 1,749 m |
| Blocks off the largest component | 0 | 2,031 (48,982 residents) |
| Parcels off the largest component | 0 | 1,504 |

Blocks snapped off the largest component, by the size of the component they land on:

| Component size | Blocks | Residents | Within 60 min, largest graph | Within 60 min, all components |
| --- | --- | --- | --- | --- |
| 2 nodes | 1,026 | 32,108 | 29,704 | 1,821 |
| 3–10 | 381 | 9,148 | 8,784 | 1,168 |
| 11–99 | 303 | 3,568 | 2,741 | 1,741 |
| 100+ (true islands) | 307 | 4,139 | 4,107 | 4,091 |

- **Stranded blocks:** 1,190 blocks (40,161 residents) land on a component with no parcel, so they have no access within 60 minutes.
- **Net effect (all_land):** 17,052 residents lose access within 10 minutes and 41,776 within 60.
- **Which snapping drives it:** a decomposition shows the drop comes mostly from blocks snapping onto fragments (−1.2 pp at 10 minutes, −3.3 pp at 60). Parcels moving off the mainland add −0.6 and −0.4 pp.

## PUB_ACCESS mapping changes (decision 10)

| Values | Records | Acres | Was | Now |
| --- | --- | --- | --- | --- |
| "Restricted - land owner permission required" (4 spellings) | 252 | 26,261 | restricted | **none** |
| "Contact landowner for additional information" (2 capitalizations) | 7,442 | 3,458,093 | unknown | **allowed** |
| "Contact landowner…: Do not promote/publish without permission" | 81 | 4,049 | unknown | **allowed**, flagged for confirmation |

| Variant | Records | Acres | ≤10 min (largest / all comp.) | ≤60 min (largest / all comp.) |
| --- | --- | --- | --- | --- |
| `all_land` | 12,851 | 4,528,983 | 24.93% / 23.77% | 86.81% / 83.74% |
| `excl_no_access` | 11,785 | 4,456,059 | 23.80% / 22.67% | 84.47% / 81.37% |
| `allowed_only` | 10,222 | 3,956,930 | 22.73% / 21.68% | 81.66% / 78.57% |

**Group changes:**

- The only S4 group that had to split is `unknown`, into `contact_landowner` and `unknown`. This is tested.
- Only those two groups were rerouted. Recombining them reproduces S4's `unknown` column exactly.

## ejblocks

**File:** `data/ejblocks/2026-12-06/ejblocks.parquet` (gitignored, 95.3 MB): 47,138 blocks × 82 columns, EPSG:4269. SHA-256 `c5e1d29ee70a5057704fac078d0cd40bd55f268748620883923d1d76af171b40`.

**Columns:**

- **Population:** `P1_001N`, `P3_001N`, `POP_U18`, and the `P2_*` columns.
- **Equity, one set per source:**
  - `DISADV_CEJST1`, `TC_CEJST1` and `CC_CEJST1`
  - `DISADV_CEJST2`, `TC_CEJST2` and `CC_CEJST2`
  - `DISADV_EJI` and `RPL_EJI`
- **Per graph `{lcc, allc}` and variant:**
  - `MIN_*`: walk minutes
  - `AC_<t>_*`: acres within t minutes
- **Snapping:** `SNAP_M_*` and `COMP_allc`.

**Disadvantaged residents per source:**

| Source | Residents | Under 18 |
| --- | --- | --- |
| CEJST 1.0 | 372,286 | 70,363 |
| CEJST 2.0 | 406,799 | 76,323 |
| EJI 2024 | 221,855 | 41,560 |

All three match S3's figures.

**`AC_t`** is new in S5 (`walk_times.acres`): the summed `CALC_AC` of every parcel whose node is within t minutes, which is v1's definition. `AC_t > 0` agrees with the nearest-parcel times everywhere.

## Grid (all-components graph)

| Layer | Variant | Pop. | Walk | Disadv. with access | Others with access | RR (95% CI) | MANOVA p |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CEJST 2.0 | all_land | all | 10 | 19.7% | 25.5% | **1.296 (1.287–1.305)** | 0.14 |
| CEJST 2.0 | all_land | all | 60 | 73.9% | 87.9% | 1.189 (1.187–1.192) | |
| CEJST 2.0 | all_land | <18 | 10 | 18.1% | 24.5% | 1.355 (1.332–1.378) | |
| CEJST 2.0 | all_land | <18 | 60 | 74.1% | 87.5% | 1.181 (1.176–1.187) | |
| CEJST 2.0 | excl_no_access | all | 10 | 19.1% | 24.2% | 1.265 (1.256–1.274) | 0.14 |
| CEJST 2.0 | excl_no_access | all | 60 | 71.3% | 85.7% | 1.202 (1.200–1.205) | |
| CEJST 2.0 | excl_no_access | <18 | 10 | 17.5% | 23.2% | 1.328 (1.304–1.351) | |
| CEJST 2.0 | excl_no_access | <18 | 60 | 71.3% | 85.2% | 1.195 (1.189–1.201) | |
| CEJST 2.0 | allowed_only | all | 10 | 18.1% | 23.2% | 1.282 (1.272–1.291) | 0.058 |
| CEJST 2.0 | allowed_only | all | 60 | 67.5% | 83.3% | 1.234 (1.231–1.237) | |
| CEJST 2.0 | allowed_only | <18 | 10 | 16.4% | 22.1% | 1.348 (1.323–1.372) | |
| CEJST 2.0 | allowed_only | <18 | 60 | 67.4% | 82.7% | 1.226 (1.220–1.233) | |
| EJI 2024 | all_land | all | 10 | 24.1% | 23.7% | 0.982 (0.974–0.990) | 0.46 |
| EJI 2024 | all_land | all | 60 | 77.9% | 84.9% | 1.089 (1.087–1.092) | |
| EJI 2024 | all_land | <18 | 10 | 21.8% | 22.7% | 1.041 (1.021–1.062) | |
| EJI 2024 | all_land | <18 | 60 | 78.9% | 84.3% | 1.069 (1.063–1.074) | |
| EJI 2024 | excl_no_access | all | 10 | 23.9% | 22.4% | 0.940 (0.932–0.947) | 0.62 |
| EJI 2024 | excl_no_access | all | 60 | 75.7% | 82.5% | 1.089 (1.086–1.092) | |
| EJI 2024 | excl_no_access | <18 | 10 | 21.6% | 21.4% | 0.994 (0.974–1.014) | |
| EJI 2024 | excl_no_access | <18 | 60 | 76.4% | 81.9% | 1.071 (1.065–1.077) | |
| EJI 2024 | allowed_only | all | 10 | 23.6% | 21.3% | 0.904 (0.897–0.912) | 0.046 |
| EJI 2024 | allowed_only | all | 60 | 74.0% | 79.5% | 1.074 (1.071–1.077) | |
| EJI 2024 | allowed_only | <18 | 10 | 21.2% | 20.3% | 0.954 (0.935–0.974) | |
| EJI 2024 | allowed_only | <18 | 60 | 74.6% | 78.7% | 1.055 (1.049–1.062) | |

The full grid, with ORs, χ² and Wilks' λ, is in `results/v2/grid.json` and `grid.csv`.

## MANOVA

`AC_5 … AC_60 ~ DISADV (0/1)`, on 47,138 blocks, unweighted:

| Record | p |
| --- | --- |
| v2a | 0.29 |
| v2-largest | 0.21 |
| v2 | 0.14 |
| Grid | 0.046 to 0.62 |

None is significant at 0.01. Notebook 4's F = 8.27 used the `TC` count, so it is not comparable.

## Actions

1. Mapping CSV updated. `walk_times.access_groups` gains the split-group rule and its helpers.
2. `walk_times.network.build_walk_graph(retain_all=)`.
3. `walk_times.rebuild` gains `--retain-all`, path overrides, `times --reuse`, component stats, and the `acres` stage.
4. New `walk_times.acres` module.
5. Fixed: with `output_path=None`, `create_ejblocks` no longer writes a shapefile literally named `None`.
6. New `src/remerge_v2.py`, with the stages `ejblocks`, `results` and `islands`.
7. Seven new tests.

## Checksums (SHA-256)

| File | SHA-256 |
| --- | --- |
| `results/v2a/results.json` | `ceb7d0d3d8e4ef916ab9535a93cb7a174283caaac791e423e1663efd1e4fe537` |
| `results/v2/results.json` | `41fd2f848c39a859d8e540eb6b75f3994c7c656a0f2589e628d354fa5f19075b` |
| `results/v2-largest/results.json` | `b4ac7ff1ed3912a824f6da45d9ed230057f25f00cefa7c0682f02a030e7ab815` |
| `results/v2/grid.json` | `de5b6af9110dfad3fa6b61783aeca0fd63181ca83bcdff87a61e68a4cf8a7063` |
| `results/v2/grid.csv` | `ea4f3134cbdfa2374d29c11a21abac89e1cc78ac0e852c7d452a140659eb8cfc` |
| `data/ejblocks/2026-12-06/ejblocks.parquet` | `c5e1d29ee70a5057704fac078d0cd40bd55f268748620883923d1d76af171b40` |
| `data/walk_times/2026-12-06-allcomponents/block_walk_times.parquet` | `71806e6323729d3d3bdd67adeb3279000876fb2e145ed5027814fff498a06862` |
| `data/walk_times/2026-12-06-largest-split/block_walk_times.parquet` | `dcf0664ed76d41b05c805772ca563f2575168c6aa411fa88c6f5877841e96e88` |

## Deviations

- **`AC_t` acres added,** because the MANOVA in v1 uses acres.
- **Island rule taken literally:** each block snaps to the nearest node in the whole graph. The 100-node and 11-node runs are diagnostics only.
- **ejblocks built by `src/remerge_v2.py`,** using the pipeline functions. Walk minutes are joined after `create_ejblocks`, because its dissolve would turn NaN into 0.
- **EJI's assignment is recorded as `nested`.**
- **The v2a → v2-largest split** is an ad hoc number; no record was written for it.
- **`ruff format --check`** flags `src/fetch_inputs.py`, which was already unformatted before S5.
- **This report** was written by the orchestrator.

## Open questions

1. **Island rule.** Choose one of:
   - (a) keep as is
   - (b) snap only to components of ≥ N nodes (with N = 100: RR 1.339 at 10 minutes, 1.219 at 60)
   - (c) snap to the largest component unless the block is on a true island
2. **"Do not promote/publish"** (81 records) is counted as allowed. Confirm?
3. **EJI 2024** shows no gap, or a reversed one, at 10 minutes. Keep it as the sensitivity layer, or also run `RPL_SER` or ≥ 0.75?
4. **MANOVA** on the 0/1 flag is never significant. Keep reporting it?
5. **Webmap (S8):** it must pick a `DISADV_*` column per layer.

## Commits

- 03005ff refresh S5: Dec 6 PUB_ACCESS decisions, all-components graph option, reachable acres
- e70587d refresh S5: create_ejblocks returns without writing when output_path is None
- 60f0f4d refresh S5: ejblocks, v2a / v2 / v2-largest results and the v2 grid
- (this report) refresh S5: session report
