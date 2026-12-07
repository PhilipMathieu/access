# How the four equity flags are built

Sources:
- **EJI 2024**: the Technical Documentation PDF (page numbers below are the printed pages, which are the same as the PDF pages) and `EJI_DATADICTIONARY_2024.csv` (field names are given in `code`).
- **CEJST 2.0**: `2.0-codebook.csv` and `readme-version-2.0.md`, both from the Zenodo zip `data/raw/cejst2/2026-12-06/2.0-shapefile-codebook.zip`.

All hashes are in `gate.json`.

| | CEJST 2.0 `SN_C` | EJI `RPL_EJI` > 0.6666 | EJI `RPL_EJI` ≥ 0.75 | EJI `RPL_SER` > 0.6666 |
|---|---|---|---|---|
| Geography | 2010 tracts (358 in Maine) | 2020 tracts (401 in Maine; 23029990000 has 0 residents and -999) | same | same |
| Rank universe | national (codebook: "All percentiles are floored"; national ranks checked against the 74,134-tract file) | national, > 82,000 tracts (p. 21) | same | same |
| Inputs | 8 categories (`threshold_category`): Climate `N_CLT`, Energy `N_ENY`, Transportation `N_TRN`, Housing `N_HSG`, Legacy pollution `N_PLN`, Water `N_WTR`, Health `N_HLTH`, Workforce `N_WKFC` | 36 indicators in 3 modules: SVM (4 domains), EBM (5 domains), HVM (5 health flags) (pp. 21, 40–41) | same as `RPL_EJI` | SVM and EBM only; HVM is excluded (pp. 22–23) |
| How the inputs are combined | Logical OR. A category is met when any of its burdens is ≥ 90th percentile **and** the socioeconomic criterion holds. For 7 categories that criterion is low income (`FPL200S`) together with a low share of higher-ed students (codebook row 139). For Workforce it is low high-school attainment. Burden-only fields: `*_EOMI`, `N_HLTH_90`, `N_WKFC_91`. | Additive. EBM and SVM module ranks are the percentile rank of the summed indicator percentile ranks (p. 26). `RPL_HVM` = (sum of 5 tertile flags) × 0.2, so it takes the values 0, 0.2, …, 1.0 (p. 27; dictionary `RPL_HVM`). `SPL_EJI` = `RPL_SVM` + `RPL_EBM` + `RPL_HVM`, then percentile-ranked into `RPL_EJI` (p. 21; worked example p. 34; Excel `PERCENTRANK.INC` pp. 37–38). Modules are weighted equally (p. 22). Domain ranks are not used in the index (p. 27). | same | Additive. `SPL_SER` = `RPL_SVM` + `RPL_EBM`, then ranked into `RPL_SER` (pp. 22–23; dictionary `SPL_SER` and `RPL_SER`) |
| Flag | `SN_C` = 1: "Definition N community, including adjacency index tracts". This also includes `ADJ_ET` (surrounded by disadvantaged tracts) and `SN_GRAND` (v1.0 tracts stay disadvantaged; see the readme) | `RPL_EJI` > 0.6666 (the top tertile; glossary, p. 6) | `RPL_EJI` ≥ 0.75 (a strict subset of the 0.6666 flag) | `RPL_SER` > 0.6666 |
| Cut on the summed ranks, as bracketed by Maine tracts | n/a | `SPL_EJI` 1.5848–1.5884 | `SPL_EJI` 1.7487–1.7627 | `SPL_SER` 1.1980–1.2007 |
| Intended use | federal disadvantaged-community designation | cumulative EJ burden. The documentation warns against using it for health-outcome studies (p. 14, p. 108) | same | the documented alternative to `RPL_EJI` when health is the outcome (p. 14, p. 108) |
| Maine flagged | 133 tracts, 406,799 residents | 72 tracts, 221,855 | 33 tracts, 96,905 | 24 tracts, 70,252 |

The cut brackets come from `eji_sum_thresholds.json`. The identities `SPL_EJI = SVM + EBM + HVM` and `SPL_SER = SVM + EBM` hold to within 2.2e-16 in the Maine file.

## What the documents do not state, and what was checked empirically

- **The CEJST low-income cut.** The codebook does not give the 65th-percentile cut. In Maine, `FPL200S` = 1 exactly when `P200_I_PFS` ≥ 0.65: the minimum flagged value is 0.65 and the maximum unflagged value is 0.64.
- **National CEJST percentiles.** These were checked from the distribution in the national file. The mean of `P200_I_PFS` is 0.495 overall, 0.69 in Mississippi and 0.30 in New Hampshire.
- **A likely dictionary typo.** The data-dictionary formula for `SPL_SVM` leaves out `EPL_POV200`, `EPL_NOHSDP` and `EPL_UNEMP`, although pp. 40–41 list them. This doesn't affect anything here, because only the published module ranks are used.
- **-999 values.** -999 means no data (p. 108). The one -999 tract has 0 residents.
- **PDF metadata.** The PDF's metadata title says "2022". The content is the 2024 documentation (108 pages).

## How the flags reach blocks and access

- Blocks and flags come from `data/ejblocks/2026-12-06/ejblocks.parquet`: 47,138 blocks and 1,362,359 residents.
  - EJI attaches to blocks by their 2020 tract.
  - CEJST attaches by the 2010 tract with the largest land overlap, using the Census 2010–2020 block relationship file (`merging.analysis.cejst_to_blocks`). Re-deriving this assignment reproduces `DISADV_CEJST2` for every block (`gate.json`).
- A block has access within t minutes when `MIN_all_land_min100` ≤ t, using the v2 headline graph. A missing value counts as no access.
- **RR** = (share of the reference group with access) ÷ (share of the group with access), so RR > 1 means less access.
  - It uses `statistical.summarize_2x2` (statsmodels `Table2x2`), which adds 0.5 to every cell when any cell is 0. This is why combinations with 100% access at 60 minutes show an RR slightly below 1.
- **Density bands** use 2020-tract residents per land km² (the sums of `P1_001N` and `ALAND20` over the tract's blocks): rural < 50, town 50–500, urban ≥ 500.
- **Band standardization** re-weights the flagged group's band-specific access to the band mix of the unflagged group (`band_standardized.csv`).
