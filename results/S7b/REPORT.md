# S7b report: comparing the equity layers

Session S7b of the access-analysis refresh, branch `refresh-v2`, 2026-12-06.

The session subagent produced this text. The harness blocked the subagent from creating this file, so the orchestrator wrote it.

The orchestrator checked the subagent's work independently:

- `uv run pytest`: 216 passed.
- The residents in `overlap.csv` sum to 1,362,359.
- All the output files and figures are present.

## Where things are

- **Code:** `src/analysis/equity_comparison.py`, with two CLI stages, `tables` and `figures`.
- **Tests:** `tests/test_equity_comparison.py`, 14 tests.
- **Outputs:** `results/v2/equity_comparison/`, indexed in its `README.md`. The plain-language write-up is `explanation.md`, and the method comparison, with citations, is `methods.md`.

## Key finding

The four layers flag different places, and in Maine, place largely determines access.

- **`RPL_EJI`:** the EJI health module (HVM) is high in rural Maine and the environmental module (EBM) is low there. That lifts 52 mostly rural tracts (164,717 residents) into `RPL_EJI` but not into `RPL_SER`.
- **`RPL_SER`:** it drops HVM, and in Maine it flags dense urban tracts close to small conserved parcels. 77% of SER-flagged residents are urban, against 12% of everyone else.
- **CEJST 2.0:** it requires low income, and its flags here are mostly energy, health and climate burdens. 64% of its flagged residents are rural.

Re-weighting each flagged group to the unflagged residents' density mix pulls the 10-minute RRs much closer together:

| Layer | Crude RR at 10 min | Density-adjusted |
| --- | --- | --- |
| CEJST 2.0 | 1.339 | 1.258 |
| EJI > 0.6666 | 0.998 | 1.093 |
| EJI ≥ 0.75 | 1.111 | 1.258 |
| SER > 0.6666 | 0.490 | 1.041 |

## Gate (`gate.json`): passed

- **Totals:** the flag combinations sum to 1,362,359 residents.
- **Per-layer counts:** each layer's flagged total matches `grid.csv` (CEJST 406,799; EJI 221,855; SER 70,252; Q75 96,905), and so do the access counts at 10 and 60 minutes.
- **Impossible combinations:** they hold 0 residents.
- **CEJST assignment:** re-deriving the 2010-tract assignment reproduces the flag for all 47,138 blocks.
- **Reproducibility:** a second `tables` run is byte-identical, and every input is hashed.

## Overlap headlines (`overlap.csv`)

The RR is at 10 minutes, against residents no layer flags.

| Combination | Residents | Access within 10 min | RR |
| --- | --- | --- | --- |
| none (reference) | 892,378 | 25.9% | — |
| CEJST2 only | 235,012 | | 1.42 |
| CEJST2 + EJI | 78,607 | | 1.69 |
| SER only | 10,537 | 84.6% | 0.31 |
| CEJST2 + SER | 2,577 | 1.9% | 13.4 |

## Drivers

- **EJI only, not SER:** 52 tracts (31 rural, 16 town, 5 urban). Median EBM 0.33, HVM 0.8.
- **SER only, not EJI:** 4 urban tracts. EBM 0.56–0.88, HVM 0.2.
- **How CEJST tracts are flagged:**
  - by at least one burden category: 113 tracts (350,979 residents)
  - by adjacency: 5 tracts (10,350)
  - grandfathered from v1.0: 15 tracts (45,470)
- **CEJST categories met, by number of tracts:** energy 86, health 85, climate 52, housing 29, transit 28, pollution 19, workforce 11, water 0.

## Files

| Kind | Files |
| --- | --- |
| Tables | `overlap.csv` (16 combinations, 4 of them impossible), `drivers.csv`, `switchers.csv` (56 tracts), `cejst_categories.csv`, `place.csv`, `band_standardized.csv`, `eji_sum_thresholds.json`, `density_bands.json` |
| Figures (PNG and SVG) | `figures/maps_flags_by_layer`, `figures/scatter_eji_modules`, `figures/access_rr_by_combination`, `figures/access_by_density_band` |

Density bands are based on 2020-tract residents per land km²: rural is below 50, town 50–500, and urban 500 or more.

## Deviations

- **Zero-cell shift:** the shared RR helper adds 0.5 to every cell when any cell is 0. Combinations with 100% access at 60 minutes therefore show RR 0.914.
- **Map tracts and insets:** tracts are drawn by dissolving land blocks, so water is blank. The insets are fixed boxes; S7c changes them to town frames.
- **CEJST assignment:** it reuses the existing `merging.analysis` function, and caches the result in `data/`, which is gitignored.
- **EJI dictionary typo:** the dictionary's formula for the social-vulnerability sum omits three indicators. This has no effect, because only the published module ranks are used.
- **CEJST thresholds:** the codebook doesn't state the 65th-percentile low-income cut or the national ranking. Both were verified from the data.
- **`explanation.md` length:** about 650 words, against a target of 400–600.

## Open questions

1. **The CEJST2 + SER pocket:** 2,577 residents at 7,434 per km², RR 13.4. Should the paper name it?
2. **Density adjustment for SER:** the adjusted SER figure rests on 5,393 rural residents in 2 tracts. Is a finer, block-level density adjustment wanted?
3. **Which EJI rank to headline, `RPL_EJI` or `RPL_SER`?** That is a framing decision.

## Commits

- `e56ee58` refresh S7b: equity-layer comparison module and tests
- `88e1803` refresh S7b: equity comparison tables, figures and write-up
- (this report) refresh S7b: session report
