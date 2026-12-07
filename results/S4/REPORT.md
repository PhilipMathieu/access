# S4 report: rebuild network and walk times

Session S4 of the access-analysis refresh, branch `refresh-v2`, 2026-12-06. The session subagent produced this text. The orchestrator wrote it to this file because the harness blocked the subagent from creating it.

The orchestrator checked the results independently:

- `uv run pytest`: 167 passed
- `fetch_inputs.py verify`: 9/9 pass
- the walk-time parquet's SHA-256 matches
- the three variant shares were recomputed from the parquet and the pinned PL pull, and match exactly (population 1,362,359)

The JSON files beside this report hold the machine-readable gate, snapping, walk-time, sanity and runtime numbers.

## Result

| Gate | Expected | Got |
| --- | --- | --- |
| Test town (Brunswick): nodes and edges vs fresh Overpass `network_type="walk"` | within ±15% | **0.00% / 0.00%**: 5,287 nodes and 13,752 edges in the Overpass graph, the extract pipeline run on the town, and the statewide graph clipped to the town |
| Every block snapped | 47,138 | **47,138** |
| Every parcel snapped | 12,851 | **all 12,849 with geometry**. OBJECTID 61733 and 76162 have no geometry in the S3 snapshot |
| Walk-time parquet with per-group and variant columns, hashed | yes | yes |
| `uv run pytest` | pass | **167 passed** (151 + 16 new) |

**Statewide walk graph:** 367,595 nodes and 892,238 directed edges, built from a raw graph of 3,247,201 nodes. Library versions: osmnx 2.2.0, networkx 3.7 and rustworkx 0.18.1.

## OSM extract (decision 5)

- **File:** `data/raw/geofabrik/2026-12-06/maine-261205.osm.pbf`.
- **OSM data as of:** 2026-12-05T21:22:02Z, from the PBF header's `osmosis_replication_timestamp` (sequence 4994).
- **Size and hash:** 91,396,494 bytes, SHA-256 `b026ae6aa2ece694e2c30b58321c865c5ae900602615adad6c4faa2d2d1531a9`. The Geofabrik MD5 matches.
- **Download path:** Geofabrik moved US states to `north-america/us/maine/`. `maine-latest` redirects to the dated daily file, which is what was downloaded.
- **Manifest:** entry `osm_geofabrik_maine`, `refetchable = false`. S3's placeholder footer is removed, and `verify` passes 9/9.

**How the graph was built (`walk_times.network`):**

1. `osmium tags-filter w/highway`.
2. `osmium extract -s complete_ways`, clipped to the Maine polygon (the union of TIGER 2020 blocks) buffered by 500 m.
3. Conversion to XML.
4. Each way was tested with OSMnx 2.2's own walk predicate (`_overpass._network_filter_matches("walk", tags)`). 257,397 of 291,054 highway ways were kept.
5. `osmium getid -r`.
6. `ox.graph_from_xml(bidirectional=True, simplify=False, retain_all=True)`.
7. `graph_from_polygon`'s own sequence: truncate, keep the largest weakly connected component, simplify, truncate again, keep the largest component again.

The largest-component step matches v1's `graph_from_place({"state": "Maine"}, network_type="walk")`.

## Snapping

Every block and every parcel is snapped to its nearest graph node, in EPSG:26919. v1 used 3857. Both CRSs are conformal, but distances are now true metres.

- **Blocks:** the centroid, or `representative_point()` when the centroid falls outside the block (3,083 blocks). This fallback is a change from `find_centroids.py`.
- **Parcels:** the centroid, as before. 882 centroids fall outside their parcel.

| Snap distance (m) | Blocks | Parcels |
| --- | --- | --- |
| median | 217 | 286 |
| p90 | 833 | 1,438 |
| p95 | 1,137 | 4,063 |
| p99 | 3,976 | 13,218 |
| max | 31,764 | 31,498 |
| count > 500 m | 11,488 (pop 205,409) | 4,076 |
| count > 1,000 m | 3,118 (pop 28,569) | 1,828 |

## Walk times

**Access groups:**

- Each non-ambiguous mapping row is grouped by its `access_class`. No non-ambiguous row is `restricted`.
- Each ambiguous value gets its own `amb_*` group, except two merged sets:
  - the 4 "land owner permission" spellings
  - the 2 "geographic areas" values
- That makes 10 groups.

The mapping is in `group_definitions.csv`.

**Routing:**

- One multi-source Dijkstra per group, on a reversed rustworkx graph.
- Travel time is length ÷ 4.5 km/h.
- Parallel edges are collapsed to the fastest.
- Times over 60 minutes are NaN.
- Each variant takes the `np.fmin` over its member groups.

### Share of residents within a walk

Shares are of 2020 residents (1,362,359).

| Group | Records | Acres | Snapped | 10 min | 60 min |
| --- | --- | --- | --- | --- | --- |
| allowed | 2,672 | 492,848 | 2,671 | 7.83% | 56.21% |
| none | 813 | 46,663 | 813 | 1.62% | 24.99% |
| unknown | 9,080 | 3,961,081 | 9,079 | 19.18% | 79.38% |
| amb_landowner_permission | 252 | 26,261 | 252 | 0.35% | 9.82% |
| amb_restricted_to_trail_area_only | 25 | 1,926 | 25 | 0.13% | 1.63% |
| amb_geographic_areas | 2 | 187 | 2 | 0.01% | 0.30% |
| amb_water_access | 2 | 14 | 2 | 0.00% | 0.05% |
| amb_guaranteed_vehicle_access | 2 | 2.3 | 2 | 0.00% | 0.12% |
| amb_easement_row | 2 | 0.9 | 2 | 0.00% | 0.07% |
| amb_private | 1 | 0.9 | 1 | 0.00% | 0.07% |

| Variant (current mapping) | Groups | 10 min | 60 min |
| --- | --- | --- | --- |
| `all_land` | all 10 | **24.93%** | **86.81%** |
| `excl_no_access` | all except `none` and `amb_private` | **24.05%** | **85.59%** |
| `allowed_only` | allowed, trail only, water access | **7.95%** | **56.31%** |

**Cross-check against the old algorithm** (`crosscheck_bounded_dijkstra.*`), on 300 random blocks:

- With parallel edges collapsed, the new and old code agree to 1e-14.
- With the old multigraph conversion, 17 of 219 reachable blocks come out slower, by up to 5.1 minutes.

## Sanity check against v1-tiles

| | 10 min | 60 min |
| --- | --- | --- |
| Share of residents with access: v1-tiles → new `all_land` | 24.41% → **24.93%** | 86.44% → **86.81%** |
| Blocks that agree | 97.88% | 98.92% |
| Residents that agree | 97.50% | 99.23% |

**Where the difference comes from:** routing on the new graph, but only to parcels also present in the archived Nov 2025 vintage, gives 24.35% at 10 minutes. Two effects follow, assuming the tiles were built from that vintage. That assumption is plausible but not verified.

- New OSM data and re-snapping: **−0.06 pp**.
- The 487 parcels added since: **+0.58 pp**.

## Runtime

The whole run took about 6 minutes, and memory peaked at 9.1 GB.

| Stage | Time |
| --- | --- |
| Graph | 227 s |
| Town gate | 97 s |
| Snapping | 13 s |
| Walk times | 13 s |
| Sanity check | 2 s |

## Outputs

These are gitignored under `data/`.

| File | SHA-256 |
| --- | --- |
| `data/walk_times/2026-12-06/block_walk_times.parquet` (47,138 × 19) | `f6b122be7f4b5991d7abb373659360e2a48fc0c5ce043562b6f5f0bc3ee09a8f` |
| `data/walk_times/2026-12-06/group_definitions.csv` | `03c768d0425c9e7f4f6496dc94af82a7b4aeb8350ab2079a29ea94f70d141687` |
| `data/walk_times/2026-12-06/block_nodes.parquet` | `f87acad60a6ea768764949ce3358e1adf96ae5d2101b9879e7db95a3836e4a8f` |
| `data/walk_times/2026-12-06/parcel_nodes.parquet` | `1339b6d9f75ca37b06e6e0ab3b85fd92550c0df1b74f822fa1bdd7e940a1cfff` |
| `data/graphs/2026-12-06/maine_walk.graphml` | `94b33964a8e97d554769f64dab5eb302ce397df44a74fc1f9d02259866dbfbfd` |

To reproduce, run `uv run python -I -m walk_times.rebuild {polygon,graph,gate,snap,times,sanity}`.

## Deviations

- **Town polygon:** taken from the OSM boundary in the extract, and compared using `graph_from_polygon`, because Nominatim isn't an allowed host.
- **Block snapping:** falls back to the representative point, and runs in EPSG:26919.
- **Old code left unchanged:** `run_pipeline.py`, `find_centroids.py` and `walk_times.calculate`. S5 reads the parquet directly.
- **This report:** written by the orchestrator, because the harness blocked the subagent from creating it.

## Open questions

1. **Old `bounded_dijkstra` parallel-edge bug.** `rx_graph.get_edge_data(u, v)` returns an arbitrary parallel edge, so the old code overstates the time for about 8% of reachable sampled blocks, by up to 5 minutes. It probably affected v1-tiles too. Fix it or retire it?
2. **Islands.** Keeping only the largest component snaps island blocks to the mainland: 11,488 blocks lie more than 500 m from their node (205k residents). Keep this for v2a, and decide for v2?
3. **Parcel centroids.** 882 fall outside their parcel. Boundary entry points are out of scope.
4. **Parcels without geometry.** The two such parcels are excluded.
5. **Stage for upload:** `data/raw/geofabrik/2026-12-06/maine-261205.osm.pbf`, 91 MB, can't be refetched.
6. **PUB_ACCESS review:** still pending. The per-group columns let S5 apply any outcome without rerouting.

## Commits

- 71eca95 refresh S4: pin the Geofabrik Maine extract (OSM 2026-12-05T21:22:02Z)
- 811e703 refresh S4: walk graph from Geofabrik via osmium + graph_from_xml, snapping, per-group walk times
- ac067e3 refresh S4: walk-time summaries, town gate, runtime log and sanity checks
- (this report) refresh S4: session report
