"""Walk time from every node to the nearest node of a source set (refresh S4).

The block-level question is "how many minutes to the nearest conserved parcel
of group g?". With parcels snapped to graph nodes, that is one multi-source
Dijkstra per group: a virtual source joined by zero-cost edges to every parcel
node, run on the graph with its edges reversed so that the distance found at
node b is the walk time *from* b *to* the nearest parcel. (The OSMnx walk
graph is bidirectional, so reversing changes nothing in practice; it keeps the
direction right on any graph.)

This replaces one bounded Dijkstra per block (``walk_times.calculate``) and
gives the same access flags: a block has a parcel within t minutes exactly when
its nearest-parcel time is <= t.
"""

from __future__ import annotations

from collections.abc import Iterable

import networkx as nx
import numpy as np
import rustworkx as rx

from config.defaults import DEFAULT_TRAVEL_SPEED


class ReverseTimeGraph:
    """Reversed rustworkx copy of an OSMnx graph weighted by walk minutes.

    Parallel edges collapse to the fastest one.
    """

    def __init__(self, G: nx.MultiDiGraph, travel_speed: float = DEFAULT_TRAVEL_SPEED):
        m_per_min = travel_speed * 1000 / 60
        self.node_ids = np.fromiter(G.nodes, dtype=np.int64, count=G.number_of_nodes())
        self.index = {int(n): i for i, n in enumerate(self.node_ids)}
        best: dict[tuple[int, int], float] = {}
        for u, v, length in G.edges(data="length"):
            if length is None:
                raise ValueError(f"edge {u}->{v} has no length")
            key = (self.index[v], self.index[u])  # reversed
            t = float(length) / m_per_min
            if t < best.get(key, np.inf):
                best[key] = t
        self.graph = rx.PyDiGraph(multigraph=False)
        self.graph.add_nodes_from(range(len(self.node_ids)))
        self.graph.add_edges_from([(a, b, w) for (a, b), w in best.items()])
        self.n_edges = len(best)

    def nearest_source_minutes(self, sources: Iterable[int], cutoff: float) -> np.ndarray:
        """Minutes from every node to its nearest node in ``sources``.

        Returns an array aligned with ``self.node_ids``; NaN where no source is
        within ``cutoff`` minutes (or none is reachable).
        """
        out = np.full(len(self.node_ids), np.nan)
        src = sorted({self.index[int(s)] for s in sources})
        if not src:
            return out
        g = self.graph
        virtual = g.add_node(None)
        try:
            g.add_edges_from([(virtual, s, 0.0) for s in src])
            lengths = rx.digraph_dijkstra_shortest_path_lengths(g, virtual, float)
        finally:
            g.remove_node(virtual)
        if lengths:
            idx = np.fromiter(lengths.keys(), dtype=np.int64, count=len(lengths))
            val = np.fromiter(lengths.values(), dtype=float, count=len(lengths))
            out[idx] = val
        out[src] = 0.0
        out[out > cutoff] = np.nan
        return out
