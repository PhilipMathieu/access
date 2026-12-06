# Access analysis refresh: scope of work

Dec 4, 2026 · @Philip · revised Dec 6, 2026 (fact-checked against the repo, the live data services and PyPI; H3 visuals folded into scope)

## Goal

Re-run the `access` pipeline on current data, re-test the headline result, and move the map and regional figures to H3 hexagons.

The headline: 20.9% of Mainers in CEJST-disadvantaged tracts have conserved land within a 10-minute walk, against 26.0% elsewhere (population-weighted risk ratio 1.244, 95% CI 1.235–1.253, 2020 blocks, CEJST 1.0 `TC > 0`). That ratio is the "24%" in the write-ups. The counts behind it are saved in the outputs of `notebooks/4 statistical_analysis.ipynb`: 77,683 of 372,286 residents of disadvantaged tracts have access, against 257,017 of 990,073 elsewhere, which adds up to Maine's full 2020 population of 1,362,359.

Deliverables:

- refreshed `ejblocks`
- the 2x2 and MANOVA results, written to versioned files
- block-level statistics, which stay the analytic unit
- H3 hex rollups at res 8 and 9, used for the webmap and the regional figures
- regenerated PMTiles, including a new hex layer
- a short note on what moved and why

Most of the code is ready. The real work is the equity layer, the conserved-lands and OSM refresh, and a working H3 crosswalk. The current one doesn't run (see H3).

## Inputs: what the analysis used vs what exists now

Two inputs need real work. The equity layer's federal source is gone, and the conserved-lands endpoint in the repo is dead. Census inputs stay current until 2030.

| Input | Used in published run (2023) | Newest available (checked Dec 4–6, 2026) | Action |
| --- | --- | --- | --- |
| Equity layer | CEJST 1.0 (`archived/cejst-me.zip`, files dated Feb 6, 2023), 2010 tracts, `TC > 0` | [CEJST 2.0](https://apps.bren.ucsb.edu/justice40/en/methodology) (Dec 2024, last federal release), still on 2010 tracts and ACS 2015–2019. The federal tool has been [offline since Jan 22, 2025](https://eelp.law.harvard.edu/tracker/ceqs-climate-economic-justice-screening-tool-removed/). The repo's CloudFront URL for the 2.0 national shapefile still returns HTTP 200 (367.6 MB zip). Community copies: [screening-tools.com](https://screening-tools.com/), whose CEJST card now reads "Version 2.2" although its update log stops at v2.1 (Mar 24, 2026), and a CC0 [Zenodo archive](https://zenodo.org/records/21843288) published Aug 7, 2026 with the 1.0 and 2.0 files | Decide (see Decisions). 2020-tract alternatives: [CDC EJI 2024](https://www.atsdr.cdc.gov/place-health/media/pdfs/2024/10/EJI_2024_Technical_Documentation.pdf) (ACS 2018–2022) and [CDC SVI 2022](https://www.atsdr.cdc.gov/place-health/php/svi/svi-data-documentation-download.html). Both were reinstated by a [late-2025 court order](https://healthjournalism.org/blog/2026/09/environmental-justice-index-data-dive/) and carry a notice that they may be removed again |
| Conserved lands | Maine GeoLibrary pull, on or before Oct 7, 2023 (pinned by DVC hash; see Risks) | `Maine_Conserved_Lands_All` FeatureServer layer 0 on `services1.arcgis.com/RbMX0mRVOFNTdLzd`: 12,851 records, native CRS EPSG:26919, `maxRecordCount` 2,000, pagination supported. The [Hub item](https://hub.arcgis.com/datasets/maine::maine-conserved-lands-1/about) was modified Jul 1, 2026, and the service data was last edited Dec 4, 2026. The repo's `gis.maine.gov/.../acf/Conserved_Lands/MapServer/0` returns 404 "Service not found" | Repoint the downloader. `archived/` holds a third vintage: 12,508 records, latest `FMUPDDAT` Jul 25, 2025, committed Nov 8, 2025. It is newer than the 2023 run and older than the live layer. It is not the baseline input |
| OSM walk network | `graph_from_place` for Maine, pinned by DVC on or before Oct 7, 2023 (exact download date not recorded) | Live OSM. OSMnx 2.2.0 (Nov 18, 2026). The repo requires `>=2.0.0` and `uv.lock` resolves 2.0.6 | Re-download and record the snapshot date |
| Census blocks | TIGER 2020 `tabblock20` | Unchanged until 2030. [TIGER/Line 2026](https://www.census.gov/geo/maps-data/data/tiger-line.html) was released Oct 14, 2026 but doesn't change 2020 blocks | None |
| Population | 2020 P.L. 94-171 (`P1_001N`, `P1_003N`, `P2_001N`, `P2_002N`) | Still the only block-level count | Add `P3_001N` (18+) to get the under-18 population |
| 2010→2020 block relationship file | Census `tab2010_tab2020_st23_me` (copy in `archived/`) | Static | Needed only if the equity layer stays on 2010 tracts |
| ACS (not used directly) | n/a | 2020–2024 5-year released [Jan 29, 2026](https://www.census.gov/newsroom/press-releases/2026/embargo-acs-5-year-estimates.html). 2021–2025 5-year release date not yet announced | Only relevant if you build your own index |
| H3 libraries | `h3` 4.3.1 and `h3pandas` 0.3.0 in `uv.lock` | `h3` 4.5.1 (Nov 18, 2026). `h3pandas` 0.3.0 is still the latest (Mar 2025). Optional: `tobler` 0.14.1 (Nov 19, 2026) | Port to the h3 v4 API and drop `h3pandas` (see H3) |

## Code changes

Most of the pipeline runs as is. The changes cluster in four places: the conserved-lands downloader, the equity join, the H3 crosswalk and the webmap.

- **Conserved-lands downloader** (`probe_data_sources.py`, `update_data_sources.py`):
  - Swap in `https://services1.arcgis.com/RbMX0mRVOFNTdLzd/arcgis/rest/services/Maine_Conserved_Lands_All/FeatureServer/0`.
  - Page through the layer with `resultOffset` in steps of 2,000. The current code sets `resultRecordCount=None`, so it would silently get only the first 2,000 of 12,851 records.
  - The Hub's "Interest1 Name/Type" are only aliases. The field names are still `HOLD1_NAME`/`HOLD1_TYPE`, matching the archived copy.
  - The shapefile export does truncate names. `CL_UNIQUEID`, `IUCN_STATUS`, `PARCEL_NAME`, `ECO_RESERVE` and `TAX_MAP_BOOK_LOT` exceed 10 characters, and `CL_UNIQUEI`/`IUCN_STATU` already appear truncated in `ejblocks`. Write GeoParquet instead (`migrate_to_geoparquet.py` exists).
- **Equity input path:** the pipeline reads `data/cejst-me.zip` (1.0), but the downloader writes `data/cejst-us.zip` (2.0) and `crop_cejst_to_state.py` writes `data/cejst-maine.shp`. Downloading 2.0 therefore never reaches the analysis. Point `run_pipeline.py` at the chosen source explicitly.
- **Equity join** (`merging/analysis.py::process_cejst_data`): it hardcodes `GEOID10`, `TC`/`CC` and the 2010→2020 crosswalk. Generalize it to take a source plus its tract vintage. A 2020-tract index joins on `GEOID20[:11]` with no crosswalk.
- **Crosswalk rounding:** `w_avg` takes `np.ceil` of the area-weighted mean (`analysis.py:260`), so any sliver of a `TC > 0` tract makes the block disadvantaged. Switch to largest-overlap assignment or a share threshold, and report how many blocks change.
- **Disadvantage flag:** the analysis uses `TC > 0`, not CEJST's own `SN_C` ("identified as disadvantaged"). In the 1.0 Maine file (358 tracts), 127 tracts have `SN_C = 1` and 122 have `TC > 0`. The difference is 5 tracts with `SN_C = 1` and `TC = 0`, which the current flag misses. No tract has `TC > 0` without `SN_C`. The webmap's hatching filter and popup in `docs/js/map.js` (lines 533 and 608) key on `TC` too.
- **Public access:** walk times count every conserved parcel, including those with no public access. `PUB_ACCESS` is free text with about 40 variants. In the archived copy:
  - 433 records say "No public access" (any case), 209 say "Not allowed – by law…", and about 240 say "Restricted – land owner permission required".
  - 7,433 (59%) say only "Contact landowner for additional information", and 1,569 are blank.

  The live layer has 617 records matching "No public%". Add an optional filter built from a mapped version of `PUB_ACCESS` (allowed / restricted / none / unknown), with `GAP_STATUS` as a secondary cut (see Decisions).
- **Census fields:** add `P3_001N` to `DEFAULT_CENSUS_FIELDS` so the 2x2 can be run for children (`P1_001N − P3_001N`).
- **Provenance:** on every pull, write these into `data/data_source_metadata.json`:
  - the OSM download date
  - the conserved-lands service's `editingInfo.dataLastEditDate` and record count (`FMUPDDAT` is not a reliable vintage marker: the archived and live layers share the same maximum)
  - the equity-layer version and SHA-256
- **Results as code:** the 2x2 risk ratio lives only in notebook `4`, although `analysis/statistical.py` already has `analyze_access_disparity`. Make that function the single source, run it from the pipeline, and write a versioned results file so v1 and v2 numbers sit side by side.
- **Docs:** the README diagram says CEJST 1.0 while `DATA_DICTIONARY.md` says 2.0. Align them with whatever the refresh uses. `cejst.pmtiles` lacks two columns that the 1.0 file has (`TA_COU_116`, `TA_COUNT_C`), so the webmap's tract layer may already be from a different vintage than the analysis. Check this when regenerating.
- **H3 and webmap:** see the next section.

## H3 for visuals

Blocks stay the unit for walk times and for the headline ratio. H3 hexes become the unit for the map and the regional figures. Hexes have equal areas, so a large rural block no longer dominates the map, and the 47,000 irregular block polygons become a few thousand cells per resolution. Aggregating block results onto hexes needs no new routing.

### Current state of the H3 code

- **Crosswalk:** `h3_utils/relationship.py` builds block-to-hex area fractions by combining an h3pandas polyfill with the hexes under each block's boundary vertices. Pipeline step 5 calls it at res 8 and writes `data/blocks/tl_2020_23_tabblock20_h3_8.parquet`.
- **It doesn't run on the locked versions.** With `h3` 4.3.1 from `uv.lock`, `h3.geo_to_h3` no longer exists, so step 5 raises `AttributeError`. `run_pipeline.py` catches the error and marks the whole run failed. The notebooks' `from h3 import h3` also fails. The `.h3.polyfill` and `.h3.h3_to_geo_boundary` accessors from h3pandas still work.
- **The population method is broken in two ways.** It selects only `GEOID20` and `geometry` before polyfilling, so `row["P1_001N"]` raises `KeyError`. Then its final `groupby("h3id").sum()` drops `GEOID20`.
- **The notebooks and the pipeline aren't connected.** Notebooks `6` to `6d` use the legacy `src/h3utils.py`, whose `h3_merge` reads a res-6 CSV (`..._h3_6.csv`). The pipeline writes a res-8 parquet. `analysis/statistical.py`, `visualization/figures.py` and the webmap are block-only, and `docs/js/map.js` has no hex layer.
- **The weighting is wrong for flags.** Notebook `6c` calls `h3_weight(df, "CC")`, which multiplies a 0/1 flag by area fraction and sums per hex. The result is a sum of block fractions, not a share of residents.

### What the hex layer shows

Each hex carries:

- residents (`P1_001N`, plus under-18)
- residents with conserved land within 5, 10, 15, 20, 30, 45 and 60 minutes, as counts and as shares
- the population-weighted mean minimum walk time
- the share of residents in disadvantaged tracts, for each equity layer used

Counts are split by fraction and summed. Shares and times are population-weighted means. Hexes with no residents are hidden or drawn as "no population", because area-only shading overstates empty land.

Resolution: res 8 hexes average 0.74 km² (edge 531 m, about 920 m across). A 10-minute walk at the pipeline's 4.5 km/h is 750 m, so a res-8 cell is roughly one 10-minute walk wide, which suits the statewide view. Res 9 cells average 0.105 km² (edge 201 m) and suit the Portland, Lewiston and Bangor insets. In the webmap, switch from res 8 to res 9 by zoom level (`maxzoom`/`minzoom` on two layers from one PMTiles source).

### What it does to the numbers

Aggregation alone is presentation. The 2x2 counts people. If each block's residents keep their own block's access and equity flag, and each block's fractions sum to 1, the hex totals reproduce the block result exactly. Build that check into the tests.

The numbers move only when access or the flag is assigned at the hex level, for example calling a hex disadvantaged when more than half its residents live in disadvantaged tracts. That is a modifiable-areal-unit choice. Keep the block ratio as the headline. Report a hex-level 2x2 at res 8 and 9 only as a labelled sensitivity check. A MANOVA on hexes changes n and adds spatial autocorrelation between neighbouring cells, so its p-values are descriptive at best.

Routing from hex centroids, with hexes as walk-time origins, would help large rural blocks whose single centroid sits far from most homes. But it is a second analysis: a new walk-time run, population still has to come from blocks, and the result isn't comparable to 1.244. It is out of scope unless the hex map becomes the main product.

### Code changes for H3

- **Port to the h3 v4 API and drop h3pandas.**
  - Replace the polyfill plus vertex sampling with `h3.h3shape_to_cells_experimental(shape, res, contain="overlap")`, which returns every cell a block touches. Sampling vertices can miss a cell that a long block edge crosses between two vertices. The function is already in 4.3.1 but marked experimental, so pin `h3` exactly.
  - Use `h3.cell_to_boundary` for hex polygons. This removes the stale `h3pandas` dependency.
- **One crosswalk, keyed both ways.** One table holds `GEOID20`, `h3id`, `res`, `area_fraction` and `pop_fraction`, written at res 8 and 9 in pipeline step 5. A block's population fraction equals its area fraction, since there is no sub-block population. Test that every block's fractions sum to 1 within tolerance.
- **Equal-area CRS:** compute intersections in EPSG:26919 (UTM 19N, which is also the conserved-lands layer's native CRS) instead of EPSG:3857. Within one block the distortion mostly cancels, but this costs nothing to fix.
- **Rollup module:** add `h3_utils.rollup(ejblocks, crosswalk, res)`, which applies the sum and weighted-mean rules above. Retire `src/h3utils.py` and update or delete notebooks `6` to `6d`.
- **Stats:** add an optional hex path to `analysis/statistical.py` that takes the hex table, with the disadvantaged-share threshold as a parameter.
- **Figures:** add hex choropleths to `visualization/figures.py` (statewide res 8, plus the three city insets at res 9) to replace the block-shaded `minimum_walk_time` figure.
- **Webmap:**
  - Export hex polygons to GeoParquet or GeoJSON and build `docs/data/hexes.pmtiles` through the existing `convert_to_pmtiles.py` (ogr2ogr plus tippecanoe), with res 8 and res 9 as separate layers.
  - Add the layers and popups to `map.js`, and keep blocks as an optional detail layer.
  - The existing H3J export (`h3_to_h3t`) needs a client that reads H3 IDs, which the MapLibre map lacks, so drop it in favour of polygons.
- **Optional, tobler:** PySAL's `tobler` 0.14.1 has `h3fy` and `area_interpolate`, which could replace the hand-rolled crosswalk. It allocates by area only, which is fine here because blocks are the population unit, but it is one more dependency for about 50 lines of code.

## Decisions and risks

The equity layer is the one decision that changes what the headline number means. The rest are scoping calls.

1. **Which equity layer leads.** CEJST 2.0 keeps the "Justice40" framing but adds almost no newer data (same 2010 tracts, ACS 2015–2019) and now rests on community mirrors. Check what the PEDP v2.1/v2.2 changes do to designations before treating them as 2.0. EJI 2024 and SVI 2022 bring 2020 tracts and ACS 2018–2022, but they measure a different construct, so a new number isn't a like-for-like update of "24%". My suggestion: headline on CEJST 2.0 from the Zenodo pin for continuity, run EJI 2024 as the sensitivity check, and say plainly which is which.
2. **All conserved land, or only publicly accessible land.** For a kids-outdoors argument, an easement with no public access shouldn't count as access. But 59% of records say only "Contact landowner", so a strict filter mostly depends on how that category is coded. Report three versions: all land, excluding explicit "no access" records, and only explicitly "allowed".
3. **Fix the flag and the rounding now or later.** Switching to `SN_C` and dropping the `ceil` changes the baseline even with old data. Doing it first, on the old inputs, separates method changes from data changes.
4. **Children as a reported group.** Cheap to add from P.L. 94-171 and directly relevant to an Every Kid Outdoors framing.
5. **Hex threshold for the sensitivity check.** For example, call a hex disadvantaged when more than 50% of its residents are in disadvantaged tracts. Pick this before seeing the results.

**Risks**

- **The 2023 walk times are gone, and that's accepted.** `data/` on this machine holds only an un-fetched LFS pointer. The DVC pointers in `725618d^` reference a Google Drive remote, and we've decided not to depend on it. A rebuild from committed files (`docs/data/blocks.pmtiles`, `archived/`, TIGER 2020) reproduces the equity split exactly (372,286 / 990,073). But it gives RR 1.307, not 1.244, because the tiles carry Nov 2025 walk times. So v1 stays a cited record from notebook `4`. Method and data effects are separated on the new data instead (v2a → v2 and v1 → v2a). Note that the live webmap already shows numbers consistent with 1.307, not the published "24%".
- **Federal EJ data can disappear again.** The EJI site itself warns that content may be removed. Pin downloads to Zenodo or a local copy with checksums.
- **OSM downloads are slow and hard to reproduce.** The full-state walk graph through Overpass is slow and can hit rate limits. A dated Geofabrik extract is more reproducible.
- **Large parcels look less accessible than they are.** Each conserved parcel snaps to the single network node nearest its centroid (`find_centroids.py`), which understates access to large parcels whose centroids are far from their edges. That is out of scope for a data refresh, but worth a sentence in the write-up. Hex visuals don't fix it.
- **h3's polygon-to-cells function is experimental.** Its API may change, so pin the version and cover it with the sum-to-1 test.

## Work plan

Roughly 6–8 working sessions, most of it compute time on the walk graph. These are my estimates, not measurements.

1. **Environment and baseline record** (half a session). Fix the environment (SciPy, certifi, the two failing tests) and remove the DVC and LFS remnants. Record v1 from the notebook `4` outputs, and rebuild `v1-tiles` (RR 1.307) from the committed files.
2. **Method fixes on the tile data** (one session). Apply the `SN_C` flag, replace `ceil` with an overlap rule, and move the results into code. Record the delta as `v1.1-tiles`.
3. **Pin inputs** (half a session). Replace DVC with `data/manifest.toml` (URL, SHA-256, size, retrieval date) and a fetch-and-verify script. Fix the conserved-lands endpoint with paging, download the live layer and the chosen equity layers, and fix the CEJST input path. Stage the two inputs that can't be re-downloaded later (the conserved-lands snapshot and the Geofabrik extract) for upload to a GitHub Release or Zenodo.
4. **Rebuild the network and walk times** (one to two sessions, mostly compute). Build a fresh OSM graph, re-snap blocks and parcels, and rerun walk times.
5. **Re-merge and re-test** (one session). Build the new `ejblocks`, run `v2a` (new data, old method) to isolate the data effect, then run the 2x2 and MANOVA for each equity layer, with and without the public-access filters, plus the under-18 cut.
6. **Port the H3 crosswalk** (half a session). Use the h3 v4 overlap containment, keep `GEOID20`, write res 8 and 9 in EPSG:26919, and add the sum-to-1 and reproduce-the-block-2x2 tests. This can run in parallel with steps 3–5.
7. **Hex rollup, figures and sensitivity check** (one session). Aggregate the refreshed `ejblocks`, produce the hex figures, and run the hex 2x2 at both resolutions with the pre-chosen threshold.
8. **Publish** (half to one session). Regenerate the block, tract and conserved-lands PMTiles and add the hex PMTiles. Wire the res 8/9 hex layers and popups into `map.js`, update the docs, and write a short v1 → v2 note that separates method changes from data changes.

## Sources

- [Harvard EELP: CEJST removed](https://eelp.law.harvard.edu/tracker/ceqs-climate-economic-justice-screening-tool-removed/)
- [CEJST 2.0 methodology (UCSB mirror)](https://apps.bren.ucsb.edu/justice40/en/methodology)
- [PEDP screening tools](https://screening-tools.com/)
- [Zenodo: CEJST v1 and v2 archive](https://zenodo.org/records/21843288)
- [CDC EJI 2024 technical documentation](https://www.atsdr.cdc.gov/place-health/media/pdfs/2024/10/EJI_2024_Technical_Documentation.pdf)
- [CDC SVI downloads](https://www.atsdr.cdc.gov/place-health/php/svi/svi-data-documentation-download.html)
- [AHCJ: EJI status in 2026](https://healthjournalism.org/blog/2026/09/environmental-justice-index-data-dive/)
- [Maine Conserved Lands on ArcGIS Hub](https://hub.arcgis.com/datasets/maine::maine-conserved-lands-1/about) and its [FeatureServer](https://services1.arcgis.com/RbMX0mRVOFNTdLzd/arcgis/rest/services/Maine_Conserved_Lands_All/FeatureServer/0)
- [Census TIGER/Line](https://www.census.gov/geo/maps-data/data/tiger-line.html)
- [Census: 2020–2024 ACS 5-year release](https://www.census.gov/newsroom/press-releases/2026/embargo-acs-5-year-estimates.html)
- PyPI release pages for `h3`, `h3pandas`, `osmnx` and `tobler` (checked Dec 6, 2026)
