# S7d report: map polish and block-level density

Session S7d of the access-analysis refresh, branch `refresh-v2`, 2026-12-06.

The session subagent produced this text. The harness blocked the subagent from creating this file, so the orchestrator wrote it.

**Checked independently by the orchestrator:**

- `uv run pytest`: 247 passed.
- No file over 25 MB was added to the branch's history.

## Gates

| Gate | Result |
| --- | --- |
| S7c hex gate | **Pass.** `results/S7c/gate.json`, `hexes.json` and the hex tables are byte-identical. The changes are display only |
| S7b `tables` gate | **Pass.** Every existing CSV and JSON is byte-identical |
| Block-density reconciliation (`block_density_gate.json`) | **Pass.** With quintiles and with deciles, the bins sum to 1,362,359 residents, and each layer's flagged total equals `grid.csv` |
| `uv run pytest` | **247 passed** (234 existing + 13 new) |

## 1. Inset town labels

`label_towns` now places labels in priority order. A town whose own label point lies outside the frame is labelled inside its largest visible piece of land instead. A label is skipped if it would leave the axes or overlap an earlier label, the legend or the scale bar.

| Inset | Labelled | Not labelled |
| --- | --- | --- |
| Portland | Portland, South Portland, Westbrook, Falmouth, Cape Elizabeth, Scarborough, Gorham, Cumberland, Yarmouth (on Cousins Island), Long Island, Chebeague Island | Peaks and Cushing are part of Portland and have no TIGER name of their own |
| Lewiston–Auburn | Lewiston, Auburn, Poland, Minot, Turner, Greene, Sabattus, Lisbon, Mechanic Falls | — |
| Bangor | Bangor, Brewer, Hampden, Hermon, Veazie, Orono, Glenburn, Holden, Orrington | Old Town is outside the frame |
| S7b flag map, Portland column | Portland, South Portland, Westbrook, Falmouth, Cape Elizabeth, Long Island, Chebeague Island | the rest collide at that size |
| S7b flag map, Lewiston–Auburn column | Lewiston, Auburn, Poland, Minot, Turner, Greene, Sabattus, Lisbon | Mechanic Falls collides |

## 2. Sea dropped from the statewide maps

- **The rule.** At statewide scale the water layer leaves out AREAWATER polygons with MTFCC H2051 and H2053. Inland lakes and rivers stay, and the insets keep the sea.
- **Mis-coded sea.** TIGER codes five open-sea areas as H2030 (lake or pond): off Cutler and Machiasport (130.7 km²), West Penobscot Bay (54.0), "Higgins Crk" off Scarborough (28.9), off Owls Head (16.1) and off Harpswell (5.6). They are listed in `MISCODED_SEA_HYDROIDS` and treated as sea, for display only.
- **The coastline.** The land outline has the sea removed, with a 40 m opening to drop slivers. A white `sea_mask` covers the seaward edges of coastal hexes, and town lines stop at the coast.
- **Land clipping is unchanged.** It still removes all water, sea included.
- **Cache.** Reference-layer cache keys now include `BUILD_VERSION`.

## 3. Footnote

Every map's note now ends with: "7 populated census blocks (24 residents) have no land area; they are counted but hidden under water." The statewide maps also say that the sea is not drawn.

## 4. Block-level density adjustment

- **Density:** each block's residents per km² of land, using `ALAND20`.
- **Bins:** population-weighted quantiles of that density across all residents. A block on a cut stays whole in the lower bin. The 7 populated blocks with no land have infinite density and go in the densest bin. Blocks with no residents carry no weight.
- **Method:** each flagged group's access is reweighted to the density mix of unflagged residents, in the same way as the existing tract-band adjustment.

| Layer | Crude 10 | Tract 10 | Block Q5 10 | Block D10 10 | Crude 60 | Tract 60 | Block Q5 60 | Block D10 60 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| CEJST 2.0 | 1.339 | 1.258 | 1.486 | 1.518 | 1.219 | 1.113 | 1.204 | 1.198 |
| EJI > 0.6666 | 0.998 | 1.093 | 1.344 | 1.338 | 1.111 | 1.133 | 1.205 | 1.195 |
| EJI ≥ 0.75 | 1.111 | 1.258 | 1.532 | 1.510 | 1.155 | 1.224 | 1.298 | 1.292 |
| SER > 0.6666 | 0.490 | 1.041 | 0.882 | 0.908 | 0.895 | 1.082 | 1.155 | 1.136 |

Crude is the unadjusted RR at 10 and 60 minutes. Tract is the existing tract-band adjustment. Q5 and D10 are the block-level adjustment with quintiles and deciles.

**What it shows:**

- **CEJST and both EJI rules:** the block-level adjustment widens the gap for all three.
- **SER at 60 minutes:** above 1 under both adjustments.
- **SER at 10 minutes:** stays below 1 (0.88–0.91). Even in the dense bins, SER-flagged residents have more access than others.
- **The weak point:** the adjusted SER figure leans on a thin, sparse bin of 1,214 residents with 1.6% access (225 residents with deciles).
- **The earlier claim** that every layer is at or above about 1 after adjustment holds at 60 minutes only. `explanation.md` now says so.

**Outputs:** `band_standardized_block.csv`, `block_density_bins.csv` and `block_density_gate.json`.

## Figures (PNG at 200 dpi, plus SVG with map layers rasterized)

- `results/v2/figures/hex_res8_{access10,disadvantaged_cejst2,walk_minutes}`: SVGs of 5.9–6.2 MB
- `results/v2/figures/hex_res9_access10_{portland,lewiston_auburn,bangor}`
- `results/v2/equity_comparison/figures/maps_flags_by_layer`: SVG of 2.2 MB

## Deviations

- **Mis-coded sea:** the five H2030 polygons are treated as sea for display.
- **Restored SVGs:** for figures that did not change, the SVGs were restored from git. Their bytes had changed only through Matplotlib's random clip-path IDs.
- **Separate block gate:** the block-density gate has its own file, so S7b's `gate.json` stays byte-identical.

## Commits

- `2a0decb` refresh S7d: sea-free statewide maps, collision-aware inset labels, block-density adjustment
- `cce6844` refresh S7d: regenerated maps, block-density tables and updated write-up
- (this report) refresh S7d: session report
