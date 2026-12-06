"""Ad hoc S4 check: multi-source walk times vs the per-block bounded Dijkstra.

Run: uv run python -I results/S4/crosscheck_bounded_dijkstra.py
"""

import numpy as np
import osmnx as ox
import pandas as pd
import rustworkx as rx

from walk_times.algorithms import bounded_dijkstra
from walk_times.calculate import add_time_attributes, get_rustworkx_graph
from walk_times.rebuild import GRAPH_PATH, PARCEL_NODES, WALK_TIMES

G = ox.load_graphml(GRAPH_PATH)
add_time_attributes(G)
rx_g, n2r, _ = get_rustworkx_graph(G)
lands = {n2r[int(n)] for n in pd.read_parquet(PARCEL_NODES).land_node.dropna()}
w = pd.read_parquet(WALK_TIMES).sample(300, random_state=1)
diffs = []
for node, t in zip(w.block_node, w.all_land, strict=True):
    d = bounded_dijkstra(rx_g, n2r[int(node)], 60.0)
    m = min((d[i] for i in lands if i in d), default=np.nan)
    diffs.append((t, m))
a = np.array(diffs)
both_nan = np.isnan(a[:, 0]) & np.isnan(a[:, 1])
print(
    "blocks",
    len(a),
    "both NaN",
    both_nan.sum(),
    "max abs diff",
    np.nanmax(np.abs(a[:, 0] - a[:, 1])),
    "nan mismatch",
    (np.isnan(a[:, 0]) != np.isnan(a[:, 1])).sum(),
)
ok = ~np.isnan(a[:, 0])
d = a[ok, 1] - a[ok, 0]
print("old - new: min", d.min(), "n>1e-6", (d > 1e-6).sum(), "n<-1e-6", (d < -1e-6).sum())
# rerun old with parallel edges collapsed to min

best = {}
for u, v, t in G.edges(data="time"):
    k = (n2r[u], n2r[v])
    best[k] = min(best.get(k, np.inf), t)
g2 = rx.PyDiGraph()
g2.add_nodes_from(range(len(n2r)))
g2.add_edges_from([(a_, b_, w_) for (a_, b_), w_ in best.items()])
r = []
for node, t in zip(w.block_node, w.all_land, strict=True):
    dd = bounded_dijkstra(g2, n2r[int(node)], 60.0)
    r.append((t, min((dd[i] for i in lands if i in dd), default=np.nan)))
r = np.array(r)
print(
    "collapsed: max abs diff",
    np.nanmax(np.abs(r[:, 0] - r[:, 1])),
    "nan mismatch",
    (np.isnan(r[:, 0]) != np.isnan(r[:, 1])).sum(),
)
