"""Ad hoc S4 check: split the v1-tiles -> new difference into lands vs OSM.

Routes to only the live parcels whose CL_UNIQUEID is also in the archived Nov 2025
conserved-lands vintage (new OSM graph, same snapping). Run:
    uv run python -I results/S4/split_effects.py > results/S4/sanity_split.json
"""

import json

import geopandas as gpd
import osmnx as ox
import pandas as pd

from walk_times.multisource import ReverseTimeGraph
from walk_times.rebuild import BLOCK_NODES, GRAPH_PATH, PARCEL_NODES, REPO, WALK_TIMES, sha256

arch_path = REPO / "archived/Maine_Conserved_Lands_All_3262415149930024919.geojson"
arch = gpd.read_file(arch_path, columns=["CL_UNIQUEID"], ignore_geometry=True)
arch_ids = set(arch.CL_UNIQUEID.dropna().astype(str))
p = pd.read_parquet(PARCEL_NODES)
p["in_archived"] = p.CL_UNIQUEID.astype(str).isin(arch_ids)
sub = p[p.in_archived & p.land_node.notna()]
rg = ReverseTimeGraph(ox.load_graphml(GRAPH_PATH))
b = pd.read_parquet(BLOCK_NODES)
t = rg.nearest_source_minutes(sub.land_node.astype("int64"), 60.0)[
    b.block_node.map(rg.index).to_numpy()
]
new = pd.read_parquet(WALK_TIMES)
pop = b.POP20.to_numpy(float)
tot = pop.sum()
out = {
    "archived_records": len(arch),
    "archived_unique_ids": len(arch_ids),
    "live_parcels_in_archived": int(p.in_archived.sum()),
    "live_parcels_not_in_archived": int((~p.in_archived).sum()),
    "archived_sha256": sha256(arch_path),
}
for m in (10, 60):
    out[f"pop_share_{m}min_archived_parcels_new_osm"] = round(float(pop[t <= m].sum() / tot), 4)
    out[f"pop_share_{m}min_all_live_parcels_new_osm"] = round(
        float(pop[new.all_land.to_numpy() <= m].sum() / tot), 4
    )
print(json.dumps(out, indent=2))
