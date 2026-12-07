# S7f: Park sensitivity runs (v2-padus, v2-padus-osm)

**Session:** S7f. **Branch:** refresh-v2. **Date:** 2026-12-07.

The v2 headline is unchanged: conserved lands only, min100 snapping. This session adds two sensitivity variants next to it.

- **v2-padus:** conserved lands plus PAD-US 4.1 Fee (`padus41_maine_fee`) polygons with `Pub_Access = OA`. They are added as access group `allowed`.
- **v2-padus-osm:** v2-padus plus OSM parks (`leisure=park|recreation_ground|common|dog_park`). Parks tagged `access=private` or `access=no` are excluded.

ParkServe is not used anywhere in this session. The pinned ParkServe 2026-05 file is not read. PAD-US 4.1 itself contains 258 added rows that TPL contributed in 2023 (`Agg_Src TPL_PADUS4_0Fee_ParkServe_DataShare_05152023`). Those rows are public-domain PAD-US content and are used as PAD-US. `inputs.json` records the split by `Agg_Src`.

## Method

1. **Destinations** (`src/analysis/park_sensitivity.py destinations`).
   - Polygons are deduplicated in sequence using S7e's rule. A candidate is kept only if more than 50% of its area lies outside the base plus the candidates already kept. Its added area counts only the part outside.
   - Candidates are ordered largest first, with ties broken by key, so the result does not depend on input order.
   - The PAD-US base is conserved lands (CL).
   - The OSM base is CL plus **all** PAD-US OA polygons, so v2-padus-osm is a superset of v2-padus.
2. **Walk times** (`times`). Walk times are computed with the v2 graph and settings:
   - all-components walk graph
   - min100 snapping
   - 4.5 km/h
   - 60-minute cutoff

   One multi-source Dijkstra runs from the added destinations. Its result is merged into the v2 `allowed` group with `np.fmin`, and the three public-access variants are rebuilt from the groups. A joint Dijkstra from the old and new sources together gives the same minutes.

   Reachable acres = v2 acres + added acres. Times are written to `data/walk_times/2026-12-06-padus{,-osm}/` with checksums. These files are not committed.
3. **Results** (`results`). Records and grids come from the same `remerge_v2` builders as v2. Those builders were moved into `headline_record` / `grid_record`, and v2 is reproduced byte for byte.
4. **Delta and density** (`delta`). This stage writes the delta table, town shares and S7d density standardization (tract bands and block quintiles/deciles). The v2 rows match S7d's `band_standardized_block.csv` exactly.

## Destinations

| Source | Candidates | Added | Added acres |
| --- | --- | --- | --- |
| Conserved lands (base) | 12,849 | | |
| PAD-US 4.1 Fee, OA | 464 | 267 | 3,551.7 |
| OSM parks (8 private/no excluded) | 1,408 | 743 | 9,184.7 |

| Town | PAD-US added (ac) | OSM added (ac) |
| --- | --- | --- |
| South Portland | 7 (199.3) | 29 (52.0) |
| Portland | 73 (612.8) | 22 (166.1) |
| Lewiston | 33 (92.6) | 15 (121.5) |
| Auburn | 13 (81.1) | 5 (89.0) |
| Bangor | 0 | 2 (60.1) |

Of the added PAD-US acres, 2,268.2 come from the TPL 2023 data share (258 polygons), 1,269.3 from TNC (8) and 14.1 from MDACF (1).

## Results

### RR (95% CI), all residents, all_land

| Layer | Walk | v2 | v2-padus | v2-padus-osm |
| --- | --- | --- | --- | --- |
| CEJST 2.0 | 10 | 1.339 (1.329–1.348) | 1.033 (1.028–1.039) | 0.913 (0.909–0.917) |
| CEJST 2.0 | 60 | 1.219 (1.217–1.221) | 1.194 (1.192–1.197) | 1.120 (1.118–1.122) |
| EJI > 0.6666 | 10 | 0.998 (0.990–1.006) | 0.743 (0.739–0.748) | 0.716 (0.712–0.719) |
| EJI > 0.6666 | 60 | 1.111 (1.108–1.113) | 1.073 (1.071–1.076) | 1.025 (1.023–1.026) |
| EJI SER > 0.6666 | 10 | 0.490 (0.486–0.494) | 0.383 (0.381–0.385) | 0.412 (0.410–0.414) |
| EJI SER > 0.6666 | 60 | 0.895 (0.894–0.896) | 0.902 (0.901–0.904) | 0.917 (0.916–0.918) |
| EJI >= 0.75 | 10 | 1.111 (1.098–1.124) | 0.692 (0.687–0.698) | 0.633 (0.629–0.637) |
| EJI >= 0.75 | 60 | 1.155 (1.150–1.159) | 1.095 (1.091–1.098) | 1.013 (1.011–1.015) |

### Access shares, flagged / other residents, all_land

| Layer | Walk | v2 | v2-padus | v2-padus-osm |
| --- | --- | --- | --- | --- |
| CEJST 2.0 | 10 | 20.1% / 26.9% | 30.7% / 31.7% | 38.8% / 35.4% |
| CEJST 2.0 | 60 | 75.3% / 91.7% | 77.0% / 92.0% | 84.0% / 94.1% |
| EJI > 0.6666 | 10 | 24.9% / 24.8% | 40.0% / 29.7% | 47.8% / 34.2% |
| EJI > 0.6666 | 60 | 79.4% / 88.2% | 82.4% / 88.5% | 89.2% / 91.4% |
| EJI SER > 0.6666 | 10 | 48.1% / 23.6% | 75.7% / 29.0% | 82.3% / 33.9% |
| EJI SER > 0.6666 | 60 | 96.4% / 86.3% | 96.4% / 87.0% | 98.8% / 90.6% |
| EJI >= 0.75 | 10 | 22.5% / 25.0% | 44.0% / 30.5% | 55.2% / 34.9% |
| EJI >= 0.75 | 60 | 75.9% / 87.6% | 80.4% / 88.0% | 90.0% / 91.1% |

### RR by public-access variant (10 / 60 min), all residents

| Layer | Variant | v2 | v2-padus | v2-padus-osm |
| --- | --- | --- | --- | --- |
| CEJST 2.0 | all_land | 1.339 / 1.219 | 1.033 / 1.194 | 0.913 / 1.120 |
| CEJST 2.0 | excl_no_access | 1.306 / 1.234 | 1.005 / 1.200 | 0.889 / 1.126 |
| CEJST 2.0 | allowed_only | 1.318 / 1.266 | 1.002 / 1.232 | 0.884 / 1.144 |
| EJI > 0.6666 | all_land | 0.998 / 1.111 | 0.743 / 1.073 | 0.716 / 1.025 |
| EJI > 0.6666 | excl_no_access | 0.954 / 1.112 | 0.713 / 1.063 | 0.691 / 1.020 |
| EJI > 0.6666 | allowed_only | 0.916 / 1.096 | 0.688 / 1.051 | 0.670 / 1.015 |
| EJI SER > 0.6666 | all_land | 0.490 / 0.895 | 0.383 / 0.902 | 0.412 / 0.917 |
| EJI SER > 0.6666 | excl_no_access | 0.465 / 0.869 | 0.368 / 0.881 | 0.398 / 0.905 |
| EJI SER > 0.6666 | allowed_only | 0.444 / 0.842 | 0.354 / 0.858 | 0.386 / 0.893 |
| EJI >= 0.75 | all_land | 1.111 / 1.155 | 0.692 / 1.095 | 0.633 / 1.013 |
| EJI >= 0.75 | excl_no_access | 1.069 / 1.178 | 0.665 / 1.089 | 0.612 / 1.007 |
| EJI >= 0.75 | allowed_only | 1.028 / 1.163 | 0.643 / 1.078 | 0.594 / 1.001 |

### Towns: share of residents with access (all_land), descriptive

| Town | Residents | Walk | v2 | v2-padus | v2-padus-osm | CEJST 2.0 flagged: v2 → padus-osm |
| --- | --- | --- | --- | --- | --- | --- |
| South Portland | 26,498 | 10 | 15.2% | 35.8% | 59.4% | none flagged |
| South Portland | 26,498 | 60 | 100.0% | 100.0% | 100.0% | none flagged |
| Portland | 68,408 | 10 | 47.2% | 78.2% | 79.5% | 71.6% → 96.9% (18,082) |
| Portland | 68,408 | 60 | 100.0% | 100.0% | 100.0% | 100.0% → 100.0% (18,082) |
| Lewiston | 37,121 | 10 | 4.8% | 52.2% | 58.2% | 1.2% → 75.6% (21,987) |
| Lewiston | 37,121 | 60 | 96.8% | 97.8% | 98.0% | 100.0% → 100.0% (21,987) |
| Auburn | 24,061 | 10 | 36.1% | 47.4% | 48.4% | 60.5% → 86.5% (6,609) |
| Auburn | 24,061 | 60 | 95.3% | 95.7% | 95.9% | 100.0% → 100.0% (6,609) |
| Bangor | 31,753 | 10 | 56.9% | 56.9% | 57.4% | 54.0% → 54.0% (12,214) |
| Bangor | 31,753 | 60 | 99.5% | 99.5% | 99.5% | 98.9% → 99.0% (12,214) |

### Density-standardized RR (all_land): crude / tract bands / block quintiles / block deciles

| Layer | Walk | v2 | v2-padus | v2-padus-osm |
| --- | --- | --- | --- | --- |
| CEJST 2.0 | 10 | 1.339 / 1.258 / 1.486 / 1.518 | 1.033 / 0.886 / 1.205 / 1.249 | 0.913 / 0.747 / 1.024 / 1.044 |
| CEJST 2.0 | 60 | 1.219 / 1.113 / 1.204 / 1.198 | 1.194 / 1.066 / 1.174 / 1.167 | 1.120 / 1.032 / 1.081 / 1.072 |
| EJI > 0.6666 | 10 | 0.998 / 1.093 / 1.344 / 1.338 | 0.743 / 0.843 / 1.083 / 1.093 | 0.716 / 0.791 / 1.031 / 1.037 |
| EJI > 0.6666 | 60 | 1.111 / 1.133 / 1.205 / 1.195 | 1.073 / 1.082 / 1.155 / 1.143 | 1.025 / 1.028 / 1.067 / 1.055 |
| EJI SER | 10 | 0.490 / 1.041 / 0.882 / 0.908 | 0.383 / 0.842 / 0.798 / 0.874 | 0.412 / 0.634 / 0.827 / 0.873 |
| EJI SER | 60 | 0.895 / 1.082 / 1.155 / 1.136 | 0.902 / 1.091 / 1.164 / 1.145 | 0.917 / 0.971 / 1.026 / 1.012 |
| EJI >= 0.75 | 10 | 1.111 / 1.258 / 1.532 / 1.510 | 0.692 / 0.847 / 1.077 / 1.099 | 0.633 / 0.727 / 0.957 / 0.966 |
| EJI >= 0.75 | 60 | 1.155 / 1.224 / 1.298 / 1.292 | 1.095 / 1.141 / 1.226 / 1.219 | 1.013 / 1.031 / 1.074 / 1.071 |

## Reading the results

- **10 minutes.** Adding PAD-US OA reverses the CEJST 10-minute disparity. RR falls from 1.34 to 1.03, then to 0.91 with OSM parks. All EJI layers move further below 1.
  - The added parks are concentrated in dense service centres, where many flagged residents live: Portland, Lewiston and Auburn.
  - Lewiston's CEJST-flagged 10-minute share rises from 1.2% to 75.6%.
- **60 minutes.** The 60-minute RRs barely move: CEJST goes 1.22 → 1.19 → 1.12, and every layer still has RR ≥ 1.0 except EJI SER.
  - At 60 minutes the gap is rural flagged tracts beyond walking range of any destination. Town parks cannot close it.
- **Density.** After density standardization (block quintiles), the CEJST 10-minute RR is still 1.49 → 1.21 → 1.02. Part of the 10-minute disparity in v2 reflects which destinations are counted, not only where people live.
- **Interpretation.** The v2 10-minute disparity is sensitive to the destination definition and should be described as "access to conserved lands", not to parks. The 60-minute disparity is robust.
- **Under-18 grids.** The under-18 grids show the same pattern (CEJST 10 min: 1.38 → 1.00 → 0.89).

## Gates

| Gate | Result |
| --- | --- |
| v2 reproduced (`results.json`, `grid.json`, `grid.csv` byte-identical) | pass (`v2_check.json`) |
| Population 1,362,359 (under-18 252,274) in every grid | pass |
| Variant minutes ≤ v2 for every block, group and variant; no access lost; acres ≥ v2 | pass (`walk_times.json`) |
| Joint-Dijkstra cross-check equals the fmin merge | pass |
| `inputs.json` with 7 pinned inputs matching the manifest, plus derived hashes | pass |
| Rerun of all stages reproduces every output byte-identically (except `runtime.json`) | pass |
| `remerge_v2.py results` still writes v2 unchanged except the `generated` date | pass (restored) |
| Tests | 316 passed (14 new in `tests/test_park_sensitivity.py`) |

## Runtime

Total wall time is about 43 s:

- destinations: 3.4 s
- times: 17.0 s (15.2 s of which is loading the graph)
- results: 13.9 s
- delta: 1.7 s
- figures: 6.6 s

## Files

- `results/v2-padus/`, `results/v2-padus-osm/`: `results.json`, `grid.json`, `grid.csv`
- `results/S7f/`:
  - `delta.csv`, `delta_tables.md`, `density_standardized.csv`
  - `destinations.csv`, `destinations.json`
  - `walk_times.json`, `v2_check.json`, `inputs.json`, `runtime.json`
- `results/S7f/figures/`:
  - `rr_park_variants.{png,svg}`
  - `access10_sp_lewiston_park_variants.{png,svg}` (inset; the SVG is clipped to the frame and dissolved by class, 2.5 MB)
- Code:
  - `src/analysis/park_sensitivity.py`
  - `src/remerge_v2.py` (`PARK_GRAPHS`, shared record and grid builders)
  - `tests/test_park_sensitivity.py`

## Deviations and caveats

- One PAD-US OA row has Category "Other" rather than Fee: Crescent Beach State Park, in the Fee file. It is included.
- OSM parks are deduplicated against all PAD-US OA polygons, not only the 267 that were added. This avoids double counting where a PAD-US polygon was itself dropped as a CL duplicate.
- CL acres use `CALC_AC`. Added acres are geometric (EPSG:26919), outside-base area only.
- A PAD-US or OSM polygon that lies mostly over a CL parcel with access `none` is not added. This is conservative: `all_land` already counts it, but `allowed_only` will not gain it.
- The RR interpretation changes at 10 minutes, as described above. The headline remains v2. These variants are sensitivity checks.
