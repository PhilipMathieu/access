# S3 report: pin inputs

Session S3 of the access-analysis refresh, branch `refresh-v2`, 2026-12-06. The session subagent produced this text. The orchestrator wrote it to this file because the harness blocked the subagent from creating it. The orchestrator then checked the work independently:

- `uv run pytest`: 126 passed
- `fetch_inputs.py verify`: 0 failures
- v1-tiles: byte-identical after a rerun
- `data/raw/` is gitignored
- the PL pull and the S3 commits contain no API key

## Result

| Gate | Expected | Got |
| --- | --- | --- |
| Conserved lands, downloaded vs live `returnCountOnly` | equal | **12,851 = 12,851** (live count queried again after the download) |
| `fetch_inputs.py verify` | every entry passes | **8/8 OK** |
| PL block pull, sum of `P1_001N` | 1,362,359 | **1,362,359** (47,138 blocks) |
| `results/v1-tiles/results.json` | byte-identical | **byte-identical** |
| `uv run pytest` | pass | **126 passed** (76 + 50 new) |
| ruff / black / isort | clean | clean |

## Correction to the session brief: CEJST 2.0 uses 2010 tracts

The Zenodo shapefile is keyed by `GEOID10` ("Census tract 2010 ID"), and its 358 Maine tract IDs are identical to CEJST 1.0's. This matches the scope of work and decision 2.

- CEJST 2.0 goes through the S2 2010→2020 path (`cejst_to_blocks`, flag `SN_C`).
- Only EJI 2024 uses the new `GEOID20[:11]` join.
- Each source declares its tract vintage, and the join follows that declaration.

## Actions

1. **Manifest and fetcher.** `data/manifest.toml` lists each input with its path, URL, SHA-256, size, date, licence, `refetchable`, kind and notes. `src/fetch_inputs.py` has four commands:
   - `verify`
   - `fetch [NAME…]`, which downloads, verifies and syncs `data/data_source_metadata.json`
   - `conserved-lands`
   - `census`

   It uses only the stdlib, requests and geopandas, and runs under `python -I`.
2. **Conserved-lands downloader.**
   - Paging: `resultOffset` with a 2,000-record page size, `orderByFields=OBJECTID`, `outSR=26919`, GeoJSON.
   - Retries with backoff on errors.
   - Checks: the record count matches the live count, `OBJECTID`s are unique, and `dataLastEditDate` is the same before and after the download.
   - Output: GeoParquet, with the raw pages kept beside it.
   - `update_data_sources.py`'s conserved-lands and CEJST paths are retired and now point to `fetch_inputs.py`.
3. **One configured path per equity source.**
   - `src/config/inputs.py` maps `cejst1`, `cejst2` and `eji2024` to manifest entries.
   - `run_pipeline.py` reads its equity, relationship and PL inputs through the manifest.
4. **Generalized equity join** (`src/merging/analysis.py`).
   - `tracts2020_to_blocks` joins 2020-tract sources to blocks by `GEOID20[:11]`.
   - `read_equity_tracts` reads CEJST 2.0 Maine from the nested Zenodo zip (about 30 s) and EJI from the CDC zip.
   - `equity_to_blocks` dispatches by source.
   - `tract_disadvantaged` gains `RPL_EJI`.
   - The CEJST 1.0 read now uses `astype(str)` in place of `converters=`, which pyogrio ignored, and the warning is gone.
   - `run_pipeline.py` gains `--equity-source {cejst1,cejst2,eji2024}`. `--equity-flag` now defaults to each source's own flag.
5. **`PUB_ACCESS` mapping.** `data/reference/pub_access_mapping.csv` is committed with all 43 values, their counts and acres, an `access_class`, the three variant columns, an `ambiguous` flag and notes. `merging/pub_access.py` validates the mapping and builds the masks. It raises an error on any unmapped value.
6. **Under-18.**
   - One `dec/pl` Census API call covering all Maine blocks, stored at `data/raw/census/2026-12-06/pl2020_st23_blocks.json`. The file holds no key.
   - `POP_U18 = P1_001N − P3_001N`.
   - Totals: P1 1,362,359, P3 1,110,085, under-18 252,274.
7. **Tests: 50 new.** `test_fetch_inputs.py` has 22, `test_equity_sources.py` 16 and `test_pub_access.py` 12.

## Manifest

| Name | Source | SHA-256 | Size (bytes) | Retrieved | Refetchable |
| --- | --- | --- | --- | --- | --- |
| `tiger2020_blocks` | Census TIGER2020 `tl_2020_23_tabblock20.zip` | `0570b36a…5d05` | 112,882,262 | 2026-12-06 | yes |
| `block_relationship_2010_2020` | Census `TAB2010_TAB2020_ST23.zip` | `4f99824f…016d0e` | 1,036,738 | 2026-12-06 | yes |
| `cejst1_maine` | `archived/cejst-me.zip` (no upstream) | `8e245d97…bd70356` | 2,990,323 | 2023-02-06 | **no** |
| `cejst2_usa` | Zenodo 21843288 `2.0-shapefile-codebook.zip` | `96bbdc0c…54aa0e0aa` | 367,608,133 | 2026-12-06 | yes |
| `eji2024_maine_csv` | CDC `EJI_2024_Maine_CSV.zip` | `f6e4410f…310947` | 158,165 | 2026-12-06 | yes |
| `eji2024_technical_documentation` | ATSDR `EJI_2024_Technical_Documentation.pdf` | `a08ff550…14b` | 1,636,935 | 2026-12-06 | yes |
| `conserved_lands` | FeatureServer → GeoParquet | `e5cb7d87…79347e` | 20,736,508 | 2026-12-06 | **no** |
| `census_pl2020_blocks` | Census API `2020/dec/pl`, Maine blocks | `e1f8ec83…09d8` | 3,731,276 | 2026-12-06 | yes |

The full hashes are in `data/manifest.toml`. Provenance notes:

- **Relationship file:** its single member is byte-identical to `archived/tab2010_tab2020_st23_me.txt`.
- **CEJST 2.0:** the Zenodo MD5 matches.
- **CEJST 1.0:** the CloudFront 1.0 state and national paths return 403. Maine could be re-derived from the national 1.0 shapefile on Zenodo, but not as this exact zip.
- **EJI:** the Maine CSV carries national percentile ranks.

## Conserved lands

| | Value |
| --- | --- |
| Live count (before and after the download) | 12,851 |
| Downloaded | 12,851 (7 pages: 6 × 2,000 + 851) |
| `dataLastEditDate` | 2026-12-04T14:18:43.861Z |
| CRS | EPSG:26919 |
| `CALC_AC` total | 4,528,983 acres (2 records have no value) |
| Records with "No public…" | 617 |

## EJI 2024 threshold (needs confirmation)

The current setting is `DISADV = RPL_EJI > 0.6666`: the top tertile of the national rank, the documentation's "high" category (Technical Documentation pp. 6, 26–27 and 37). `-999` counts as not disadvantaged.

- **Not a published cut-off:** CDC publishes no cut-off for `RPL_EJI` itself, so this threshold is a choice.
- **The common alternative:** ≥ 0.75, the EJI Explorer's quartile legend. It flags 33 tracts, against 72 for the current setting.
- **A documentation caveat:** p. 107 advises against using `RPL_EJI` to study *health* outcomes, because it already contains health factors. `RPL_SER` excludes the health module and is the documented alternative.

## Equity layers in Maine

| Layer | Tract vintage | Maine tracts | Flagged |
| --- | --- | --- | --- |
| CEJST 1.0 | 2010 | 358 | `SN_C` 127; `TC > 0` 122 |
| CEJST 2.0 | 2010 (same IDs) | 358 | **`SN_C` 133**; `TC > 0` 113 |
| EJI 2024 | 2020 | 401 of 407. The 6 missing are water tracts with population 0; 1 tract is `-999` | `RPL_EJI > 0.6666`: 72 |

From CEJST 1.0 to 2.0, 6 tracts gained `SN_C` and none lost it. In CEJST 2.0, 20 tracts have `SN_C = 1` with `TC = 0`, against 5 in 1.0.

Preliminary equity splits at block level, using PL population. S5 produces the actual results.

| Layer, flag, assignment | Disadv. blocks | Disadv. pop | Of which under 18 | Other pop |
| --- | --- | --- | --- | --- |
| CEJST 1.0, `TC`, ceil (v1) | 21,212 | 372,286 | 70,363 | 990,073 |
| CEJST 1.0, `SN_C`, largest overlap (v1.1) | 21,681 | 382,149 | 72,020 | 980,210 |
| CEJST 2.0, `TC`, ceil | 19,306 | 351,367 | 66,443 | 1,010,992 |
| **CEJST 2.0, `SN_C`, largest overlap (v2 headline)** | 22,296 | **406,799** | 76,323 | 955,560 |
| EJI 2024, `RPL_EJI > 0.6666`, nested | 10,716 | 221,855 | 41,560 | 1,140,504 |

## `PUB_ACCESS` mapping

| Class | Records | Acres |
| --- | --- | --- |
| allowed | 2,699 | 494,788 |
| restricted | 254 | 26,447 |
| none | 814 | 46,663 |
| unknown | 9,084 | 3,961,084 |

| Variant | Records | Acres |
| --- | --- | --- |
| `all_land` | 12,851 | 4,528,983 |
| `excl_no_access` (all except none) | 12,037 | 4,482,320 |
| `allowed_only` | 2,699 | 494,788 |

### Ambiguous values (11 values, 287 records), for review

| Value | Records | Acres | Mapped as |
| --- | --- | --- | --- |
| `Restricted - land owner permission required` (4 spellings, one with a trailing space) | 252 | 26,262 | restricted |
| `Restricted to trail area only` | 25 | 1,926 | allowed |
| `Restricted: access restricted to certain geographic areas` (2 forms) | 2 | 187 | restricted |
| `Private` | 1 | 0.9 | none |
| `Water access` | 2 | 14 | allowed |
| `Guaranteed Vehicle Access` | 2 | 2.3 | unknown |
| `Easement ROW` | 2 | 0.9 | unknown |

**"Contact landowner for additional information"** (3.46 M acres, 76% of all acres) maps to `unknown`, and so do null, blank and `Unknown`. That leaves `allowed_only` with 11% of acres.

## Deviations

- **CEJST 2.0 vintage:** it is on 2010 tracts, against the brief (see the correction above). It is read from the national zip at run time.
- **Two extra pinned files:** the EJI technical documentation, and the Census relationship zip, whose member is byte-identical to the archived `.txt`.
- **`update_data_sources.py`:** retired for conserved lands and CEJST rather than repaired.
- **`run_pipeline.py`:**
  - Input paths now come from the manifest, which fixes paths that didn't exist.
  - It prefers the pinned PL pull, so an API key isn't needed when the pull exists.
  - The record gains `method.equity_source`, and `inputs.cejst` is renamed `inputs.equity`.
- **`src/config/defaults.py`:** `P3_001N` added to `DEFAULT_CENSUS_FIELDS`. This is a different line from S6's H3 constants.
- **`create_ejblocks(flag=None)`:** now defaults to each source's own flag. That is still `TC` for `cejst1`.
- **The manifest is written by code:** S4 adds the Geofabrik entry with `upsert_entry`.

## Open questions

1. **EJI threshold:** keep `> 0.6666`, switch to ≥ 0.75, or use `RPL_SER`?
2. **The 11 ambiguous `PUB_ACCESS` values,** especially "land owner permission required" (252 records): should these count as `restricted` or `none`?
3. **`allowed_only` strictness:** it excludes "Contact landowner", which is 76% of acres.
4. **S8:** `crop_cejst_to_state.py`, `validate_data.py`, `README_CEJST.md` and `DATA_DICTIONARY.md` still reference `data/cejst-us*`.
5. **Snapshots to stage for upload:** `data/raw/conserved_lands/2026-12-06/` (20.7 MB parquet plus 49 MB of raw pages) and `archived/cejst-me.zip`.

## Commits

- 033018c refresh S3: input manifest, fetch_inputs.py and a paged conserved-lands downloader
- cc68ff0 refresh S3: equity join for 2020-tract sources, under-18 and --equity-source
- 940e5d9 refresh S3: PUB_ACCESS mapping for the three public-access variants
- (this report) refresh S3: session report
