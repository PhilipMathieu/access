# S1b report: Python and package bumps

Session S1b of the access-analysis refresh, branch `refresh-v2`, 2026-12-06. The session subagent produced this text. The orchestrator wrote it to this file after the harness blocked the subagent from creating it.

## Result

| Gate | Expected | Got |
| --- | --- | --- |
| Python | 3.13 | 3.13.12 (uv-managed) |
| `uv run pytest` | all pass | 57 passed, 0 failed (after both commits) |
| `results/v1-tiles/results.json` | identical | **byte-identical** to the pre-bump file (`cmp`); the orchestrator reran it independently and it was still identical |
| `results/v1/results.json` | identical | byte-identical |
| v1-tiles blocks | 47,138 | 47,138 (TIGER 47,138, population 1,362,359) |
| h3 / h3pandas | unchanged | 4.3.1 / 0.3.0 |

| v1-tiles | Disadv. access | Other access | RR (95% CI), full precision |
| --- | --- | --- | --- |
| 10 min | 74,321 / 372,286 | 258,265 / 990,073 | 1.307 (1.2972415344366501–1.3161523093396283) |
| 60 min | 274,602 / 372,286 | 902,977 / 990,073 | 1.236 (1.2339825949018133–1.2389561213668143) |

The gate run covers the pandas-3-sensitive code that S2–S5 rely on:

- `process_cejst_data`: GEOID string concatenation, the merge with the CEJST shapefile, and `groupby.agg` with the custom weighted-ceil function
- the TIGER merge
- `pd.crosstab`

## Versions, before and after

Python went from 3.11.15 to 3.13.12.

### Runtime (commit f8a64c4)

| Package | Before | After | Lower bound in `pyproject.toml` |
| --- | --- | --- | --- |
| pandas | 2.3.3 | 3.1.2 | >=2.0.0 → >=3.0.0 |
| numpy | 2.2.6 | 2.5.5 | >=1.24.0 → >=2.5.0 |
| scipy (transitive) | 1.17.1 | 1.18.1 | not listed |
| osmnx | 2.0.6 | 2.2.0 | >=2.0.0 → >=2.2.0 |
| networkx | 3.4.2 | 3.7 | >=3.0 → >=3.7 |
| geopandas | 1.1.1 | 1.2.1 | >=0.14.0 → >=1.2.0 |
| statsmodels | 0.14.5 | 0.15.0 | >=0.14.5 → >=0.15.0 |
| shapely / pyogrio / pyproj (transitive) | 2.1.2 / 0.11.1 / 3.7.x | 2.2.0 / 0.13.0 / 3.8.0 | |
| pyarrow / rustworkx / matplotlib | 22.0.0 / 0.17.1 / 3.10.7 | 26.0.1 / 0.18.1 / 3.11.2 | unchanged |
| requests / certifi / census / contextily | 2.32.5 / 2025.10.5 / 0.8.24 / 1.6.2 | 2.34.2 / 2026.11.20 / 0.8.27 / 1.7.1 | unchanged |
| ipykernel / ipywidgets / jsonschema / nbconvert / python-dotenv / tqdm | 7.1.0 / 8.1.8 / 4.25.1 / 7.16.6 / 1.2.1 / 4.67.1 | 7.4.0 / 8.1.9 / 4.26.0 / 7.17.2 / 1.2.4 / 4.70.1 | unchanged |
| h3 (via h3pandas) | 4.3.1 | 4.3.1 (held in the lock only) | none |
| h3pandas | 0.3.0 | 0.3.0 | unchanged |

### Dev group (commit c436105)

| Package | Before → after |
| --- | --- |
| ruff | 0.14.5 → 0.17.6 |
| black | 25.11.0 → 26.12.0 |
| isort | 7.0.0 → 9.0.2 |
| mypy | 1.18.2 → 2.4.1 |
| pytest | 9.0.0 → 9.2.0 |
| pytest-cov | 7.0.0 → 7.1.0 |
| bandit | 1.8.6 → 1.9.4 |
| pip-audit | 2.9.0 → 2.10.1 |
| pre-commit | 4.4.0 → 4.7.0 |

The `.pre-commit-config.yaml` revs were updated to match:

- pre-commit-hooks v6.0.0
- black 26.12.0, with `language_version` python3.13
- isort 9.0.2
- ruff-pre-commit v0.17.6
- mirrors-mypy v2.4.1
- bandit 1.9.4
- nbQA 1.10.0
- language-formatters v2.16.0

## Code and config changes

1. **Python 3.13:** set in `.python-version` and as `requires-python >=3.13`, in the black, ruff and mypy targets, in the CI workflows (`code-quality.yml`, `security.yml`), and in README, CONTRIBUTING and `.cursor/*`.
2. **`src/merging/analysis.py` (`create_ejblocks`):** the chained `merge["POPDENSE"].replace(np.inf, np.nan, inplace=True)` silently does nothing under pandas 3 copy-on-write. It became an assignment. This restores the pandas 2 behaviour and is not a method change.
3. **`src/walk_times/calculate.py` and `src/find_centroids.py`:** `ox.project_graph(G, crs)` became `ox.project_graph(G, to_crs=crs)`. `to_crs` has been keyword-only since osmnx 2.0, so this is a pre-existing bug that S4 would have hit.
4. **`tests/test_walk_times.py::TestCalculate::test_load_graph`:** the `project_graph` mock now uses `autospec=True`, so the test fails on the old call and passes on the fix.
5. **`uv.lock`:** ran `uv lock --upgrade`, then held h3 at 4.3.1.

### Checked and unaffected by pandas 3

- **`dissolve(aggfunc="sum")` over str-dtype GEOIDs:** still concatenates.
- **`converters=str` plus string concatenation:** merges cleanly with the GEOID10 read by pyogrio.
- **`groupby.agg(w_avg)` label lookups:** unaffected.
- **`find_centroids` `dropna(inplace=True)`:** acts on the frame itself.
- **Other pandas 3 hazards:** there are no writes into `.values` and no `fillna(method=)`, `applymap` or `delim_whitespace`.

**osmnx smoke test:** an offline run on a synthetic graph covered `save_graphml`, `load_graph`, `graph_to_gdfs`, `nx_to_rustworkx` and rustworkx Dijkstra on osmnx 2.2.0, networkx 3.7 and rustworkx 0.18.1.

## Dev-tool check (check mode only)

- **ruff 0.17.6:** `src` and `tests` are clean. The 43 notebook findings are the same ones ruff 0.14.5 gave.
- **black 26.12.0:** no files changed.
- **isort:** clean.
- **mypy 2.4.1:** no issues. The `cenpy.*` and `h3pandas.*` overrides are unused.
- **bandit:** no issues.

## Deviations

- **Pre-commit revs:** set from PyPI versions instead of `pre-commit autoupdate`, which needed GitHub access.
- **h3 hold:** lock-only, so a bare `uv lock --upgrade` would move h3 again. S6 pins it.
- **`project_graph` fix:** this predates the bump. It was fixed because S4 needs it.
- **This report:** written by the orchestrator, as described at the top.

## Follow-ups

- **S6:** pin h3 exactly, remove h3pandas, and drop the unused mypy overrides.
- **Notebook lint:** the notebooks' ruff findings fall outside the per-file ignores. S7 retires the stale notebooks.
- **Pre-commit revs:** run `pre-commit run --all-files` once with GitHub access, to confirm the revs resolve.
- **S3:** the `converters=` argument to `gpd.read_file` is still ignored by pyogrio.

## Commits

- f8a64c4 refresh S1b: Python 3.13 and runtime dependency bumps
- c436105 refresh S1b: bump dev tools and pre-commit revs
