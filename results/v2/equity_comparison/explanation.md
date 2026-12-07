# Why the equity layers give such different access results

At 10 minutes, the risk ratio (RR) for flagged residents is 1.339 under CEJST 2.0. Under EJI it is 0.998 at `RPL_EJI` > 0.6666, 1.111 at `RPL_EJI` ≥ 0.75, and 0.490 at `RPL_SER` > 0.6666 (`results/v2/grid.csv`; RR > 1 means flagged residents are less likely to reach conserved land). The layers disagree because they flag different places; access is measured the same way for all of them. **Shown** marks results computed in this folder; **Inferred** marks interpretation.

## What each layer adds up

**Shown.** EJI sums three national percentile ranks: social vulnerability (SVM), environmental burden (EBM) and a health module (HVM). HVM counts five health flags and scores 0, 0.2, …, 1.0 (Technical Documentation, pp. 21, 26–27). `RPL_SER` drops HVM and ranks SVM + EBM alone (pp. 22–23). CEJST 2.0 works differently. A tract qualifies when it is low income and has at least one burden at or above the 90th percentile, or when it is surrounded by such tracts, or when it was already flagged in v1.0 (`methods.md`).

## Who gets flagged in Maine

**Shown** (`drivers.csv`, `eji_tracts.csv`):
- Maine scores low on the national environmental-burden module. The median `RPL_EBM` is 0.12 across all tracts but 0.05 in rural tracts. Air pollution (EBM domain 1) is about 0.02 everywhere.
- Health scores run the other way. The median `RPL_HVM` is 0.6 in rural tracts and 0.4 in urban ones.

The two EJI flags therefore select different tracts (`switchers.csv`):
- **52 tracts, 164,717 residents, are flagged by `RPL_EJI` but not by `RPL_SER`.** They are mostly rural or town: 31 rural, 16 town, 5 urban. Their median EBM is 0.33 and their median HVM is 0.8. In every one of them, SVM + EBM falls below the SER cut (about 1.20), and the HVM score lifts the total over the EJI cut (about 1.59). The right panel of `figures/scatter_eji_modules.png` shows this.
- **Four tracts, 13,114 residents, are flagged by `RPL_SER` but not by `RPL_EJI`.** All four are urban, with high EBM (0.56–0.88) and HVM 0.2. Their transportation (0.99) and hazardous-site (0.90) domains are high.

Overall, 77% of SER-flagged residents live in urban tracts, against 12% of everyone else (`band_standardized.csv`). CEJST leans the other way: 64% of its flagged residents are rural, against 32% of others. Its categories in Maine are mostly energy (86 tracts), health (85) and climate (52) (`cejst_categories.csv`).

## Place drives the access gap

**Shown** (`place.csv`, `figures/access_by_density_band.png`):
- The density band decides most of the access gap. Across all residents, the share who reach conserved land within 10 minutes is 15% in rural tracts, 29% in town tracts and 39% in urban tracts.
- SER-flagged residents are mostly urban, so 48% of them have access, against 24% of others.
- CEJST-flagged residents are mostly rural, so 20% of them have access, against 27% of others.

The flag combinations make the same point (`overlap.csv`, `figures/access_rr_by_combination.png`):

| Combination | Residents | RR at 10 min | Median walk |
|---|---|---|---|
| SER only | 10,537 | 0.307 | 5.7 min |
| CEJST 2.0 only | 235,012 | 1.422 | 31.1 min |
| No layer flags (reference) | 892,378 | — | 19.9 min |

**Shown** (`band_standardized.csv`): standardizing each flagged group to the band mix of unflagged residents moves the 10-minute RRs much closer together:

| Layer | Crude RR | Standardized RR |
|---|---|---|
| CEJST 2.0 | 1.339 | 1.258 |
| EJI | 0.998 | 1.093 |
| Q75 | 1.111 | 1.258 |
| SER | 0.490 | 1.041 |

Within a band, flagged residents usually have less access than others, though not everywhere: urban CEJST and urban SER residents do better. The SER standardized figure rests on only 5,393 rural SER residents, so treat it as fragile.

## What this does and does not show

**Inferred.**
- The opposite signs mostly come from construction choices meeting Maine's geography. HVM rewards rural chronic-disease burden. Without HVM, the remaining burden signal in Maine is urban, and urban Maine sits close to small conserved parcels.
- CEJST's income gate and its energy, health and climate burdens pull it toward rural Maine.
- None of the layers is "wrong". They measure different things. The EJI documentation itself advises against using `RPL_EJI` when health is the outcome (pp. 14, 108).
- The band standardization is coarse: three bands and tract-level density. It shows that place is the main confounder. It does not show that no gap remains.
