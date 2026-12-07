# S5b report: apply the post-S5 decisions

Session S5b of the access-analysis refresh, branch `refresh-v2`, 2026-12-06. It applies the user's decisions after S5 (plan decision 11).

The session subagent produced this text. The harness blocked the subagent from creating this file, so the orchestrator wrote it, and also checked the results independently:

- `uv run pytest`: 182 passed.
- v1-tiles is byte-identical after a rerun.
- The v2a and v2-largest hashes are unchanged.
- The v2 record has a total of 1,362,359 and RR 1.339 / 1.219.
- `grid.csv` has 48 rows.

The full 48-row grid, with ORs, χ² and Wilks' λ, is in `results/v2/grid.csv` and `grid.json`.

## Result

| Gate | Expected | Got |
| --- | --- | --- |
| Population in every record | 1,362,359 (under 18: 252,274) | **yes** |
| Grid complete | 48 2x2s | **24 cells, 48 2x2s**, MANOVA in the 12 all-residents cells |
| `results/v1-tiles/results.json` | byte-identical | **byte-identical** |
| `results/v2a/`, `results/v2-largest/` | unchanged | **unchanged**. Recomputed on the new ejblocks and equal to the committed files |
| `uv run pytest` | pass | **182 passed** (174 + 8 new) |
| Reproducible | | a second run gave byte-identical files |

**Headline (v2):**

- **Inputs:** CEJST 2.0 `SN_C`, largest overlap, all conserved land.
- **Snapping:** blocks and parcels snap only to network components of ≥ 100 nodes.
- **RR:** **1.339 (1.329–1.348)** at 10 minutes and **1.219 (1.217–1.221)** at 60.

## Delta table

| Version | Equity / method | Graph / snapping | Walk | Disadv. pop | Disadv. with access | Others with access | All with access | RR (95% CI) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v1 (published) | CEJST 1.0 TC>0, ceil | 2023 | 10 | 372,286 | 20.9% | 26.0% | 24.57% | 1.244 (1.235–1.253) |
| v1-tiles | same | Nov 2025 tiles | 10 | 372,286 | 20.0% | 26.1% | 24.41% | 1.307 (1.297–1.316) |
| v1.1-tiles | CEJST 1.0 SN_C, overlap | Nov 2025 tiles | 10 | 382,149 | 19.4% | 26.4% | 24.41% | 1.358 (1.348–1.368) |
| v2a | CEJST 1.0 TC>0, ceil | 2026, largest comp. | 10 | 372,286 | 20.0% | 26.8% | 24.93% | 1.338 (1.328–1.348) |
| v2-largest | CEJST 2.0 SN_C, overlap | 2026, largest comp. | 10 | 406,799 | 20.1% | 27.0% | 24.93% | 1.345 (1.335–1.354) |
| v2-allcomp | CEJST 2.0 SN_C, overlap | 2026, all comp., any snap | 10 | 406,799 | 19.7% | 25.5% | 23.77% | 1.296 (1.287–1.305) |
| **v2** | CEJST 2.0 SN_C, overlap | 2026, snap ≥ 100 nodes | 10 | 406,799 | 20.1% | 26.9% | 24.84% | **1.339 (1.329–1.348)** |
| v1 (published) | | 2023 | 60 | 372,286 | 72.9% | 90.5% | 85.72% | 1.242 (1.239–1.244) |
| v1-tiles | | Nov 2025 tiles | 60 | 372,286 | 73.8% | 91.2% | 86.44% | 1.236 (1.234–1.239) |
| v1.1-tiles | | Nov 2025 tiles | 60 | 382,149 | 73.8% | 91.4% | 86.44% | 1.239 (1.236–1.241) |
| v2a | | 2026, largest | 60 | 372,286 | 74.2% | 91.6% | 86.81% | 1.235 (1.232–1.237) |
| v2-largest | | 2026, largest | 60 | 406,799 | 75.3% | 91.7% | 86.81% | 1.219 (1.217–1.221) |
| v2-allcomp | | 2026, any snap | 60 | 406,799 | 73.9% | 87.9% | 83.74% | 1.189 (1.187–1.192) |
| **v2** | | 2026, snap ≥ 100 | 60 | 406,799 | 75.3% | 91.7% | 86.81% | **1.219 (1.217–1.221)** |

RR change at 10 minutes, with 60 minutes in brackets:

| Step | Change |
| --- | --- |
| v1 → v1-tiles | +0.063 (−0.006) |
| v1-tiles → v1.1-tiles (method only) | +0.051 (+0.002) |
| v1-tiles → v2a (data only) | +0.031 (−0.002) |
| v2a → v2-largest | +0.007 (−0.016); method +0.053, CEJST 1.0 → 2.0 −0.046 |
| v2-largest → v2 (islands, as decided) | **−0.006 (0.000)** |
| v2-allcomp → v2 (fragments no longer snap targets) | +0.043 (+0.030) |

## Grid (v2), all conserved land

Other variants are in `grid.csv`.

| Layer | Pop. | Walk | Disadv. pop | Disadv. with access | Others with access | RR (95% CI) | MANOVA p |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CEJST 2.0 | all | 10 | 406,799 | 20.1% | 26.9% | **1.339 (1.329–1.348)** | 0.15 |
| CEJST 2.0 | all | 60 | 406,799 | 75.3% | 91.7% | 1.219 (1.217–1.221) | |
| CEJST 2.0 | <18 | 10 | 76,323 | 18.5% | 25.6% | 1.383 (1.360–1.407) | |
| CEJST 2.0 | <18 | 60 | 76,323 | 75.4% | 91.2% | 1.211 (1.205–1.216) | |
| EJI `RPL_EJI > 0.6666` | all | 10 | 221,855 | 24.9% | 24.8% | 0.998 (0.990–1.006) | 0.21 |
| EJI `RPL_EJI > 0.6666` | all | 60 | 221,855 | 79.4% | 88.2% | 1.111 (1.108–1.113) | |
| EJI `RPL_EJI > 0.6666` | <18 | 10 | 41,560 | 22.6% | 23.7% | 1.048 (1.028–1.068) | |
| EJI `RPL_EJI > 0.6666` | <18 | 60 | 41,560 | 80.2% | 87.6% | 1.093 (1.087–1.098) | |
| EJI `RPL_SER > 0.6666` | all | 10 | 70,252 | 48.1% | 23.6% | 0.490 (0.486–0.494) | 0.90 |
| EJI `RPL_SER > 0.6666` | all | 60 | 70,252 | 96.4% | 86.3% | 0.895 (0.894–0.896) | |
| EJI `RPL_SER > 0.6666` | <18 | 10 | 12,094 | 39.2% | 22.7% | 0.579 (0.566–0.593) | |
| EJI `RPL_SER > 0.6666` | <18 | 60 | 12,094 | 96.7% | 85.9% | 0.889 (0.886–0.892) | |
| EJI `RPL_EJI ≥ 0.75` | all | 10 | 96,905 | 22.5% | 25.0% | 1.111 (1.098–1.124) | 0.34 |
| EJI `RPL_EJI ≥ 0.75` | all | 60 | 96,905 | 75.9% | 87.6% | 1.155 (1.150–1.159) | |
| EJI `RPL_EJI ≥ 0.75` | <18 | 10 | 18,718 | 20.4% | 23.7% | 1.162 (1.128–1.196) | |
| EJI `RPL_EJI ≥ 0.75` | <18 | 60 | 18,718 | 77.1% | 87.2% | 1.131 (1.122–1.140) | |

RR by access variant, all residents, at 10 / 60 minutes:

| Layer | all_land | excl_no_access | allowed_only |
| --- | --- | --- | --- |
| CEJST 2.0 | 1.339 / 1.219 | 1.306 / 1.234 | 1.318 / 1.266 |
| EJI > 0.6666 | 0.998 / 1.111 | 0.954 / 1.112 | 0.916 / 1.096 |
| EJI SER | 0.490 / 0.895 | 0.465 / 0.869 | 0.444 / 0.842 |
| EJI ≥ 0.75 | 1.111 / 1.155 | 1.069 / 1.178 | 1.028 / 1.163 |

The MANOVA is a secondary result, and none is significant at 0.01. The smallest p is 0.014 (EJI `allowed_only`). For CEJST 2.0 `allowed_only`, p = 0.028.

## Equity layers

| Layer | Tracts flagged | Blocks | Residents | Under 18 |
| --- | --- | --- | --- | --- |
| CEJST 1.0, TC > 0 (v2a only) | 122 / 358 (2010) | 21,212 | 372,286 | 70,363 |
| CEJST 2.0, SN_C = 1 | 133 / 358 (2010) | 22,296 | 406,799 | 76,323 |
| EJI 2024, RPL_EJI > 0.6666 | 72 / 401 (2020) | 10,716 | 221,855 | 41,560 |
| EJI 2024, RPL_SER > 0.6666 | 24 / 401 | 1,566 | 70,252 | 12,094 |
| EJI 2024, RPL_EJI ≥ 0.75 | 33 / 401 | 4,813 | 96,905 | 18,718 |

No Maine tract has exactly 0.75, so `≥` and `>` flag the same tracts. One tract is −999 and is not flagged.

## EJI comparison

The EJI layers disagree with CEJST 2.0 and with each other:

- **`RPL_EJI > 0.6666`:** no gap at 10 minutes (RR 0.998), reversed under the narrower variants, and a modest gap at 60 minutes (about 1.10).
- **`RPL_EJI ≥ 0.75`:** points the same way as CEJST but is smaller (1.111 at 10 minutes, 1.155 at 60). The gap holds in every variant and for children.
- **`RPL_SER > 0.6666`:** reverses sharply (RR 0.49 at 10 minutes). Its 24 tracts are dense, at about 45 residents per block against a statewide mean of 29. 48% of their residents have conserved land within 10 minutes, against 24% elsewhere. The social-environmental rank seems to pick out urban burden, and urban blocks sit near small conserved parcels.

Every EJI reading flags far fewer residents than CEJST 2.0 (70k–222k against 407k). Only CEJST 2.0 and `RPL_EJI ≥ 0.75` show a consistent access gap. **The headline result depends on the equity layer.**

## Islands under the ≥ 100-node rule

- **Snap targets:** 13 of the 4,469 components have 100 or more nodes. The smallest one any block snaps to has 105 nodes.
- **True-island blocks:** 466 blocks with 4,603 residents, on 12 non-mainland components. These components hold 536 parcels (15,833 acres). 27 blocks (40 residents) sit on a component with no parcel.

| True-island residents (4,603), all_land | Largest component | All components, any snap | **≥ 100 nodes (v2)** |
| --- | --- | --- | --- |
| Within 10 min | 98.6% | 64.7% | **73.5%** |
| Within 60 min | 99.3% | 95.1% | **99.1%** |

| Statewide | Largest component | All components | **v2 (≥ 100)** |
| --- | --- | --- | --- |
| Blocks snapped > 500 m (residents) | 11,488 (205,409) | 10,789 (193,148) | **11,223 (201,708)** |
| Blocks snapped > 1,000 m (residents) | 3,118 (28,569) | 2,500 (22,314) | **2,822 (24,349)** |
| Residents with no parcel within 60 min | 179,698 | 221,468 | **179,706** |
| Residents within 10 / 60 min | 24.93% / 86.81% | 23.77% / 83.74% | **24.84% / 86.81%** |

The island components, from the mean block location (place names are the subagent's reading):

| Place | Blocks | Residents |
| --- | --- | --- |
| Vinalhaven | 141 | 1,346 |
| Peaks Island | 84 | 1,040 |
| Islesboro | 47 | 597 |
| Chebeague | 29 | 440 |
| North Haven | 42 | 414 |
| Swan's Island | 39 | 353 |
| Long Island (Casco Bay) | 30 | 262 |
| Monhegan | 4 | 64 |
| Frenchboro | 15 | 31 |
| Two Lincoln County coastal components | 11 | 24 |
| **Component 7:** inland Cumberland County | 24 | 32 |

Component 7 (183 nodes) is probably a mainland network fragment, not an island.

## ejblocks

**File:** `data/ejblocks/2026-12-06/ejblocks.parquet` (gitignored, 98.9 MB). 47,138 × 111 columns, EPSG:4269. SHA-256 `14a4f4ea6c8b5fe418cb8642debf984f50ae27e4d7e2f8aa0bc4492474307cf7`.

**New columns:**

- `RPL_SER`, `DISADV_EJI_SER` and `DISADV_EJI_Q75`.
- The `*_min100` walk columns: `SNAP_M`, `COMP`, `MIN_*` and `AC_*`.

The 82 S5 columns and the geometry are unchanged.

## Actions

1. **`walk_times.rebuild --min-component-nodes N`** for snap, times, acres and sanity, with new `snapping.snap_targets` and `component_sizes`. The min100 run took 15 s for snapping, 14 s for times and 17 s for acres.
2. **`tract_disadvantaged`:**
   - adds the `RPL_SER` flag;
   - adds a `comparison` (`>` or `>=`) next to `threshold`;
   - both pass through `tracts2020_to_blocks` and `equity_to_blocks`.
3. **`src/remerge_v2.py`:**
   - a `min100` graph;
   - the layers `eji2024_ser` and `eji2024_q75`;
   - the v2 and v2-allcomp records and the 48-row grid;
   - recompute checks for v2a and v2-largest;
   - an `islands-min100` stage.
4. **S5's grid files** moved unchanged to `results/v2-allcomp/`.
5. **8 new tests:** 5 for min-component snapping and 3 for the EJI flags.

## Checksums (SHA-256)

| File | SHA-256 |
| --- | --- |
| `results/v2/results.json` | `ebe85880768a80b46b81f98c24ef02d6d6c633c661803a8a81eb374f26b795d4` |
| `results/v2/grid.json` | `9c64f2ea75f8439eaf837319ca4ee8ff92cc6d4a3b0d1711195e8fe6e633a810` |
| `results/v2/grid.csv` | `c81d13d9bca55970c69d11ff98cfa721631261920c38174edf1f2f0b51d07aa7` |
| `results/v2-allcomp/results.json` | `98b03c75fc885b823a94229e64b7c756c69b1fbc175b13915b15048886b05e86` |
| `results/v2a/results.json` (unchanged) | `ceb7d0d3d8e4ef916ab9535a93cb7a174283caaac791e423e1663efd1e4fe537` |
| `results/v2-largest/results.json` (unchanged) | `b4ac7ff1ed3912a824f6da45d9ed230057f25f00cefa7c0682f02a030e7ab815` |
| `data/ejblocks/2026-12-06/ejblocks.parquet` | `14a4f4ea6c8b5fe418cb8642debf984f50ae27e4d7e2f8aa0bc4492474307cf7` |
| `data/walk_times/2026-12-06-min100/block_walk_times.parquet` | `7cc45a9ff10f77d89d9d6931a2e06b23092cb02c672997be851233a163c62774` |

## Deviations

- **ejblocks hash in v2a and v2-largest:** their records still name the S5 hash (`c5e1d29e…`), because those files had to stay byte-identical. Their numbers are confirmed equal on the rebuilt file.
- **v2-allcomp:** its `results.json` was regenerated with the new version name. The S5 grid files that were moved there still say `version: "v2"` inside.
- **Grid-file move:** it landed in the code commit (df69efb).
- **Formatting:** `ruff format --check` still flags `src/fetch_inputs.py`, which predates S5.
- **This report** was written by the orchestrator.

## Open questions

1. **Component 7:** it is a likely mainland fragment above N = 100, with 32 residents and a negligible effect. Keep N = 100?
2. **Framing `RPL_SER`:** it reverses the gap. Present it as a measure of a different, urban burden?
3. **Webmap (S8):** it needs a `DISADV_*` column per layer. The headline walk column is `MIN_*_min100`.

## Commits

- df69efb refresh S5b: min-component snapping option and EJI RPL_SER / comparison flags
- eea6538 refresh S5b: v2 headline on components >= 100 nodes, v2-allcomp, 48-row grid, ejblocks rebuild
- (this report) refresh S5b: session report
