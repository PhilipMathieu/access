# S7c report: town and water boundaries on the maps

Session S7c of the access-analysis refresh, branch `refresh-v2`, 2026-12-06.

The session subagent produced this text. The harness blocked the subagent from creating this file, so the orchestrator wrote it.

**Checked by the orchestrator:**

- `uv run pytest`: 234 passed.
- The only file committed under `data/` is `data/manifest.toml`. It is tracked by design: `data/.gitignore` lists it as an exception, and S3 and S4 committed it too.

## Result

| Gate | Expected | Got |
| --- | --- | --- |
| The hex rollup reproduces the v2 block 2x2 at 10 and 60 min, res 8 and 9, for CEJST 2.0 and the 3 EJI layers | difference 0 | **Pass.** All 16 checks have a difference of 0, before and after rounding |
| Residents in the blocks, res-8 hexes and res-9 hexes | 1,362,359 | 1,362,359 in all three |
| Re-running S7b's `tables` stage | byte-identical | **Byte-identical**: `gate.json` and every CSV and JSON |
| `uv run pytest` | pass | **234 passed** (216 + 18 new) |
| Reproducible | | A second `hexes` run gave a byte-identical `hexes.json`, including the parquet hashes |

The full details are in `results/S7c/gate.json`, `crosswalk.json`, `hexes.json` and `before_after.json`.

## Actions

1. **Inputs pinned.** `fetch_inputs.py tiger-reference` downloads each TIGER file into its own new folder. Each file is pinned in `data/manifest.toml` (URL, SHA-256, size, retrieved 2026-12-06), and `verify` reports 0 failures.
   - The coastline file was not fetched. AREAWATER already covers the sea inside the state: 11,746.8 km² of water, against 11,744.9 km² of `AWATER20` in the blocks.
   - `config/inputs.py` gains `COUSUB_INPUT`, `AREAWATER_INPUTS` and `MAINE_COUNTY_FIPS`.
2. **Blocks clipped to land** (`src/h3_utils/land.py`). AREAWATER is subtracted from each block in EPSG:26919.
   - Land parts under 1 m² are dropped. Without this, coincident TIGER edges leave about 112,000 tiny slivers.
   - A block with no land of at least 1 m² keeps its original geometry.
   - `hex_figures.py crosswalk` writes `data/blocks/tl_2020_23_tabblock20_land.parquet` and builds the crosswalks from it. The ring-1 repair is kept.
   - `cells_for_geometry` now accepts GeometryCollections.
3. **Reference layers** (`src/visualization/reference_layers.py`).
   - A registry holds two layers, `towns` and `water`. Both are built from pinned inputs, simplified for each scale (`state` or `inset`), and cached under `data/reference_layers/`, keyed by the inputs' hashes.
   - `draw_reference_layers(ax, names, scale, bounds)` draws the named layers and returns their legend handles.
   - A commented stub describes how to add roads from `PRISECROADS`.
   - `town_frame` and `label_towns` frame the insets and label the towns.
4. **Styling.**
   - Water is `#c5cdd3`, a desaturated grey-blue (chroma about 3). It is at least 10 CIE76 units from every colour in the `Blues` ramp and about 10 from the "No residents" grey `#e4e4e4`. That grey stays 8.4 units from the 0% blue.
   - Town lines are `#6f6f6f`, 0.18 pt on statewide maps and 0.55 pt on insets, drawn under the water.
5. **Figures regenerated.**
   - Insets are framed on their towns plus 1 km, at a width-to-height ratio of 1.2, with major towns labelled.
   - The data note now sits below the colour bar.
   - In the S7b flag map, tracts are dissolved from the land-clipped blocks. Water appears on every panel; town lines appear only on the insets.
   - Map layers are rasterized in the SVGs, so the S7b flag map's SVG shrinks from 229 MB to 2 MB.

## Land clipping (47,138 blocks)

| Status | Blocks | Residents |
| --- | --- | --- |
| Unchanged (touch no water) | 31,555 | 996,125 |
| Clipped | 11,624 | 366,210 |
| Fallback (no land) | 3,959 | 24 |

- The fallback blocks are exactly the blocks with `ALAND20 = 0`.
- 7 of them are populated, with 24 residents in total: 230010465004005, 230050120023013, 230099666002001, 230190245001043, 230259659001070, 230270430003001 and 230310360024027.
- Clipping removed 3,759 km² of water.

## Before (S7) and after (S7c)

| | Res 8 | Res 9 |
| --- | --- | --- |
| Populated hexes | 66,269 → 65,847 | 425,436 → 420,332 |
| Removed | 422 (325 of them at least 50% water) | 5,104 (4,752 of them at least 50% water) |
| Added | 0 | 0 |
| Residents in removed hexes | 38.9 | 197.3 |
| Residents moved between hexes | 1,882 | 2,575 |
| Block–cell pairs | 315,465 → 305,254 | 1,273,225 → 1,224,551 |
| Blocks with the ring-1 repair | 4 → 44 | 22 → 100 |

**Hex-classified RR** (a sensitivity check only, per decision 12):

| Layer, walk | Res 8 before | Res 8 after | Res 9 before | Res 9 after | Block |
| --- | --- | --- | --- | --- | --- |
| CEJST 2.0, 10 min | 1.3987 | 1.3989 | 1.3429 | 1.3428 | 1.339 |
| CEJST 2.0, 60 min | 1.2203 | 1.2203 | 1.2193 | 1.2193 | 1.219 |
| `RPL_EJI > 0.6666`, 10 min | 1.0372 | 1.0372 | 1.0220 | 1.0221 | 0.998 |
| `RPL_SER > 0.6666`, 10 min | 0.4820 | 0.4820 | 0.4893 | 0.4894 | 0.490 |
| `RPL_EJI ≥ 0.75`, 10 min | 1.3499 | 1.3497 | 1.1439 | 1.1442 | 1.111 |

No RR changes by more than 0.0003, so the clipping is essentially a visual fix.

S7's unclipped hex tables are kept in `data/hexes/2026-12-06/s7_unclipped/` (gitignored).

## Input pins

Retrieved 2026-12-06 from `www2.census.gov/geo/tiger/TIGER2020/`. The full SHA-256 values are in `data/manifest.toml`.

| Manifest name | Bytes | SHA-256 (prefix) |
| --- | --- | --- |
| `tiger2020_cousub` | 3,574,941 | `757586fa…` |
| `tiger2020_areawater_23001` | 675,030 | `221cf973…` |
| `tiger2020_areawater_23003` | 432,913 | `bce96bc2…` |
| `tiger2020_areawater_23005` | 572,159 | `837c0e5d…` |
| `tiger2020_areawater_23007` | 401,226 | `02ce9579…` |
| `tiger2020_areawater_23009` | 855,255 | `9d69a947…` |
| `tiger2020_areawater_23011` | 309,369 | `7b740ec3…` |
| `tiger2020_areawater_23013` | 740,012 | `78316c44…` |
| `tiger2020_areawater_23015` | 673,583 | `d164e11d…` |
| `tiger2020_areawater_23017` | 731,892 | `ad0c7abe…` |
| `tiger2020_areawater_23019` | 1,376,207 | `76b04f40…` |
| `tiger2020_areawater_23021` | 2,028,909 | `d92c6b77…` |
| `tiger2020_areawater_23023` | 387,711 | `0854698f…` |
| `tiger2020_areawater_23025` | 890,247 | `317c0f30…` |
| `tiger2020_areawater_23027` | 353,922 | `d1ecad42…` |
| `tiger2020_areawater_23029` | 2,195,072 | `775deb97…` |
| `tiger2020_areawater_23031` | 320,132 | `e4d162ee…` |

## Figures

**`results/v2/figures/`** (PNG at 200 dpi, plus SVG):

| File | Frame |
| --- | --- |
| `hex_res8_access10` | statewide |
| `hex_res8_disadvantaged_cejst2` | statewide |
| `hex_res8_walk_minutes` | statewide |
| `hex_res9_access10_portland` | Portland, South Portland and Westbrook (about 34 × 28 km) |
| `hex_res9_access10_lewiston_auburn` | Lewiston and Auburn (about 32 × 27 km) |
| `hex_res9_access10_bangor` | Bangor and Brewer (about 21 × 18 km) |

**`results/v2/equity_comparison/figures/maps_flags_by_layer.{png,svg}`** was also regenerated.

`rr_versions_and_grid` and S7b's other figures are unchanged, because they contain no maps. Both figure READMEs are updated.

## Deviations

- **`data/manifest.toml` committed:** it is a tracked exception, as explained above.
- **Gate tightened:** it now requires a difference of 0 for every layer, and the population to reconcile.
- **Summaries location:** they go to `results/S7c/`, and S7's own files are left as they were.
- **More blocks repaired:** the ring-1 repair now fires more often, because h3's overlap mode misses edge cells more often on clipped shapes.
- **Water drawn over the hexes:** the water layer masks the seaward parts of coastal hexes.
- **Statewide S7b panels:** they show water only, without town lines.
- **Extra output:** the inset SVGs are new.

## Open questions

1. The town frames are large because Portland's Casco Bay islands widen its extent. Should the insets frame on the mainland only, or use a tighter crop?
2. The statewide maps show the sea out to the state line as a grey-blue band. Keep it, or drop the sea polygons (MTFCC H2051/H2053)?
3. The 7 populated blocks with no land (24 residents) are drawn on their water geometry, and the water layer hides them.

## Commits

- `52587a8` refresh S7c: clip blocks to land, town and water reference layers
- `187e1dc` refresh S7c: land-clipped hex gate, before/after counts and regenerated maps
- (this report) refresh S7c: session report
