# S1 report: environment and baseline record

Session S1 of the access-analysis refresh, branch `refresh-v2`, 2026-12-06.

## Result

| Gate | Expected | Got |
| --- | --- | --- |
| `uv run pytest` | all pass | 57 passed, 0 failed |
| v1-tiles blocks | 47,138 | 47,138 |
| v1-tiles disadvantaged / other population | 372,286 / 990,073 | 372,286 / 990,073 (exact) |
| v1-tiles RR (10 min) | 1.307 (≈1.297–1.316) | 1.307 (1.297–1.316) |

## Actions

### Tools (Homebrew)

`brew install tippecanoe gdal osmium-tool` completed with exit code 0.

- tippecanoe v2.79.0
- GDAL 3.13.3 "Iowa City"
- osmium-tool 1.19.1

Also in use: Homebrew 7.0.19 and uv 0.13.13. No taps were added, removed or trusted.

### Environment

- **uv.lock:** kept the existing uncommitted change, which adds `tenacity` (9.2.1).
- **SciPy:** ran `uv lock --upgrade-package scipy`. uv resolved **scipy 1.17.1 for Python 3.11** and 1.18.1 for Python ≥ 3.12, because scipy 1.18 requires Python ≥ 3.12 and `.python-version` is 3.11. scipy 1.17.1 imports cleanly, including `scipy.stats`, so the `__thread_bss` dlopen error is gone. This differs from the plan, which named 1.18.1.
- **certifi:** ran `uv sync --reinstall-package certifi` (certifi 2025.10.5). `requests.get('https://pypi.org')` returns 200 with `REQUESTS_CA_BUNDLE` unset.
- **Editable install (found during the session, fixed):** the `force-include` under `[tool.hatch.build.targets.wheel]` caused the "editable" install to *copy* `src/{config,merging,analysis,...}` into `.venv/site-packages`. Tests and scripts imported those copies instead of `src/`, which would have hidden S2's code changes. I removed `force-include`; `packages = ["src/..."]` already maps `src/<pkg>` to `<pkg>`, which I checked with `uv build`. `merging.__file__` now resolves to `src/`.

### Tests

The two known failures were test bugs; the code was correct in both cases.

1. **`TestBlocks::test_create_trip_time_columns_values`.** Commit 3541887 (Nov 2025) deliberately made `create_trip_time_columns` cumulative: `AC_t` is the acres where `trip_time <= t`, and 0.0 otherwise. The docstring documents this. The test still asserted the pre-2025 behaviour, where `AC_t` was non-NaN only where `trip_time == t`. I rewrote the test to assert the cumulative semantics. The analysis is unaffected because notebook 4's access flag ORs over all bins `<= t`, which gives the same result under either semantics. The tiles are cumulative too: `AC_10 >= AC_5` and `AC_60 >= AC_45` in every block.
2. **`TestAnalysis::test_create_ejblocks`.** The mocked `process_cejst_data` returned a frame whose index had no name. The real function returns `groupby("GEOID20")` output, with the index named `GEOID20`, and `create_ejblocks` merges `on="GEOID20"` by index level. I fixed the mock to match the real return value.
3. **`tests/test_analysis.py`:** this failed only because SciPy would not import. It now passes (10 tests).
4. **Extra fix (test pollution):** `TestAnalysis::test_fetch_census_data` wrote its one mocked census row into the real `data/cache/census/` under the key that a real Maine 2020 `P1_001N, P1_003N` fetch would use. A later pipeline run could have silently loaded that fake row. The test now uses `tmp_path`, and I deleted the polluted cache file.

### DVC and Git LFS remnants

- Removed `.gitattributes` (it held only LFS rules).
- Ran `git rm data/pipeline_log.txt` (an LFS pointer).
- Replaced the DVC-generated `data/.gitignore` (from commit 4d33a73 "Add dvc files") with ignore-all, except `.gitignore` and `manifest.toml` (for S3).
- Removed the `dvc pull` and `git lfs` instructions from `.cursor/project.md` and `.cursor/quick-reference.md`.
- `src/remove_dvc.py` did not exist.
- `archived/` was left untouched.
- The remaining grep hits for `dvc` and `lfs` are in the two plan documents, where they are historical and correct.

### Baseline records

Script: `src/baseline_from_tiles.py` (run with `uv run python -I`).

- `v1` writes `results/v1/results.json`.
- `tiles --tiger <zip>` writes `results/v1-tiles/results.json`.

Both records have the same structure: counts, share with access, RR and OR from statsmodels `Table2x2` with 95% CIs, and chi². The `tiles` record also lists input SHA-256s and checks. `pmtiles` 3.8.1 and `mapbox-vector-tile` 2.2.0 were added as dev dependencies.

RR is defined as P(access | not disadvantaged) / P(access | disadvantaged), as in notebook 4.

| Version | Walk | Disadv. access | Other access | RR (95% CI) | OR (95% CI) |
| --- | --- | --- | --- | --- | --- |
| v1 (published) | 10 min | 77,683 / 372,286 = 20.9% | 257,017 / 990,073 = 26.0% | 1.244 (1.235–1.253) | 1.330 (1.318–1.342) |
| v1 (published) | 60 min | 271,449 / 372,286 = 72.9% | 896,336 / 990,073 = 90.5% | 1.242 (1.239–1.244) | 3.552 (3.517–3.587) |
| v1-tiles | 10 min | 74,321 / 372,286 = 20.0% | 258,265 / 990,073 = 26.1% | 1.307 (1.297–1.316) | 1.415 (1.402–1.428) |
| v1-tiles | 60 min | 274,602 / 372,286 = 73.8% | 902,977 / 990,073 = 91.2% | 1.236 (1.234–1.239) | 3.688 (3.651–3.725) |

About the v1 record:

- The source is `notebooks/4 statistical_analysis.ipynb`, cell 9 (10 min) and cell 12 (60 min).
- It is marked `"rerunnable": false`.
- The statistics recomputed from the published counts reproduce every printed value, and chi² agrees to 2 decimal places (3786.72 and 68597.99).

About v1-tiles:

- Population checks: the tiles and TIGER each have 47,138 blocks; the population total is 1,362,359; no block is missing population or TC.
- At 10 minutes, the gap between v1 and v1-tiles is on the access side only, as the plan expected.
- At 60 minutes, v1 and v1-tiles are close: RR 1.242 against 1.236.

## Checksums (SHA-256)

| Input | SHA-256 |
| --- | --- |
| `data/raw/tiger2020/2026-12-06/tl_2020_23_tabblock20.zip` (from www2.census.gov, 107.7 MB, retrieved 2026-12-06) | `0570b36a68b14f08ba23eb69d44f48b03c2c7e40e7cb6c3a0df0bdc5b3dc5d05` |
| `docs/data/blocks.pmtiles` | `0ea22e262277a1ae2f9c0eb465477cfe120a77eb5a07d39376e6f9ede69be62f` |
| `archived/cejst-me.zip` | `8e245d97fce7f25c52876a03a77cf0fdca3f00941c68343338521dc61bd70356` |
| `archived/tab2010_tab2020_st23_me.txt` | `0388e49bfe046c204ce344295e3a21b40f357eb6a85f9863f61e6ee3dd2264f5` |

## Package versions (venv, Python 3.11.15)

| Package | Version |
| --- | --- |
| scipy | 1.17.1 |
| statsmodels | 0.14.5 |
| numpy | 2.2.6 |
| pandas | 2.3.3 |
| geopandas | 1.1.1 |
| pyogrio | 0.11.1 |
| osmnx | 2.0.6 |
| requests | 2.32.5 |
| certifi | 2025.10.5 |
| tenacity | 9.2.1 |
| h3 | 4.3.1 |
| h3pandas | 0.3.0 |
| pmtiles | 3.8.1 |
| mapbox-vector-tile | 2.2.0 |
| pytest | 9.0.0 |

## Deviations

- **SciPy version:** 1.17.1 instead of 1.18.1. 1.18.x needs Python ≥ 3.12, and the project is pinned to 3.11. The lock keeps both versions, selected by Python-version markers.
- **`pyproject.toml`:** `force-include` was removed to fix the stale-copy editable install. This was not in the S1 task list.
- **`data/.gitignore`:** rewritten, not just left in place. It now ignores everything under `data/` except `.gitignore` and `manifest.toml`.
- **`tests/test_merging.py::test_fetch_census_data`:** changed to use `tmp_path`. This was not one of the two known failures.
- **Prototype `$TMPDIR/repro.py`:** it was not in `$TMPDIR` (`/var/folders/...`). I found it at `/private/tmp/claude-501/repro.py` and used that copy.

## Open questions and notes for later sessions

- **CEJST read in `process_cejst_data` (S3):** the function passes `converters={"GEOID10": str}` to `gpd.read_file`. pyogrio ignores this and warns ("driver ESRI Shapefile does not support open option CONVERTERS"). The results are still exact because GEOID10 is already a string in the shapefile, but the argument does nothing. S3 is already fixing the CEJST input path and can clean this up there.
- **`POPDENSE` in `create_ejblocks`:** `merge["POPDENSE"].replace(np.inf, np.nan, inplace=True)` is chained assignment. pandas 2.3 warns about it, and under pandas 3 / copy-on-write it will silently stop replacing inf. I did not change it because it affects the MANOVA covariates (a method question).
- **Commit history:** the first commit attempt accidentally swept the staged `.gitattributes` and `pipeline_log.txt` deletions into the environment commit. I rewrote the local, unpushed S1 commits with `git reset --soft`, so the final history is clean.
