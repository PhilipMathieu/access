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

**Shown.** Two density adjustments re-weight each flagged group to the density mix of the residents that layer does not flag. The first uses three tract bands (`band_standardized.csv`). The second uses each block's own density, residents per land km² from `ALAND20`, cut into population-weighted quintiles or deciles over all residents (`band_standardized_block.csv`). Blocks with no residents carry no weight. The 7 populated blocks with no land (24 residents) go in the densest bin.

| Layer | Crude 10 min | Tract bands | Block quintiles | Block deciles | Crude 60 min | Tract bands | Block quintiles | Block deciles |
|---|---|---|---|---|---|---|---|---|
| CEJST 2.0 | 1.339 | 1.258 | 1.486 | 1.518 | 1.219 | 1.113 | 1.204 | 1.198 |
| EJI | 0.998 | 1.093 | 1.344 | 1.338 | 1.111 | 1.133 | 1.205 | 1.195 |
| Q75 | 1.111 | 1.258 | 1.532 | 1.510 | 1.155 | 1.224 | 1.298 | 1.292 |
| SER | 0.490 | 1.041 | 0.882 | 0.908 | 0.895 | 1.082 | 1.155 | 1.136 |

Both adjustments pull SER up from 0.49, so density explains most of its apparent advantage. The block-level adjustment widens the gap for CEJST and both EJI rules: within the same block density, their residents reach conserved land less often than others. Quintiles and deciles agree to within 0.03.

**The conclusion that every layer is at or above about 1 after adjustment holds at 60 minutes, but not at 10 minutes.** At 60 minutes, every layer is between 1.13 and 1.30 under both block cuts. At 10 minutes, SER is 0.88 (quintiles) or 0.91 (deciles). SER residents in the two densest quintiles have more access than others there: 55% against 36%, and 35% against 29% (`block_density_bins.csv`). That figure is fragile too. The sparsest quintile holds only 1,214 SER residents (225 in the sparsest decile), and only 1.6% of them have access, yet that quintile gets a fifth of the weight. The tract-band SER figure, 1.04, rests on 5,393 rural residents in 2 tracts.

## What this does and does not show

**Inferred.**
- The opposite signs mostly come from construction choices meeting Maine's geography. HVM rewards rural chronic-disease burden. Without HVM, the remaining burden signal in Maine is urban, and urban Maine sits close to small conserved parcels.
- CEJST's income gate and its energy, health and climate burdens pull it toward rural Maine.
- None of the layers is "wrong". They measure different things. The EJI documentation itself advises against using `RPL_EJI` when health is the outcome (pp. 14, 108).
- The tract-band adjustment is coarse: three bands and tract-level density. The block-level adjustment is finer. Both show that place is the main confounder for SER. Neither shows that no gap remains: after the block adjustment, the gap grows for CEJST and EJI.
