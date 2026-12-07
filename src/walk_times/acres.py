"""Acres of conserved land reachable within each trip time, per block (refresh S5).

v1's ``ejblocks`` carried ``AC_t``: the summed ``CALC_AC`` of every parcel whose
snapped node lies within ``t`` minutes of the block's node (cumulative over
trip times; built by ``walk_times.calculate`` + ``merging.blocks``). The 2x2
only needs ``AC_t > 0``, which S4's nearest-parcel times already give, but the
MANOVA uses the acreages themselves as its dependent variables.

This module rebuilds ``AC_t`` on the S4 graphs with one bounded Dijkstra per
distinct parcel node (``scipy.sparse.csgraph.dijkstra`` with ``limit``) on the
reversed walk-time graph of :class:`walk_times.multisource.ReverseTimeGraph`,
so a distance found from parcel ``p`` to node ``b`` is the walk time from ``b``
to ``p``. Parallel edges are already collapsed to the fastest there.

Acres are accumulated per access group; a variant's acreage is the sum over
its member groups (groups partition the parcels).
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

from walk_times.multisource import ReverseTimeGraph

logger = logging.getLogger(__name__)

# csgraph treats a stored zero as "no edge" in some code paths; zero-length
# OSM edges get a negligible positive weight instead.
_MIN_WEIGHT = 1e-12


def reverse_csr(rg: ReverseTimeGraph) -> csr_matrix:
    """The reversed walk-time graph as a CSR matrix (minutes)."""
    edges = rg.graph.weighted_edge_list()
    a = np.fromiter((e[0] for e in edges), dtype=np.int64, count=len(edges))
    b = np.fromiter((e[1] for e in edges), dtype=np.int64, count=len(edges))
    w = np.fromiter((e[2] for e in edges), dtype=float, count=len(edges))
    w = np.maximum(w, _MIN_WEIGHT)
    n = len(rg.node_ids)
    return csr_matrix((w, (a, b)), shape=(n, n))


def reachable_acres(
    rg: ReverseTimeGraph,
    parcel_nodes: pd.Series,
    parcel_weights: pd.DataFrame,
    target_nodes: np.ndarray,
    trip_times: list[int],
    chunk: int = 64,
) -> dict[int, pd.DataFrame]:
    """Summed parcel weights within each trip time of each target node.

    Args:
        rg: Reverse walk-time graph.
        parcel_nodes: Graph node id of each parcel (index aligned with
            ``parcel_weights``); parcels with a missing node are skipped.
        parcel_weights: One column per group, the parcel's acres in its own
            group's column and 0 elsewhere (NaN counts as 0).
        target_nodes: Graph node ids to report (e.g. the distinct block nodes).
        trip_times: Thresholds in minutes; a parcel counts at ``t`` when its
            walk time is ``<= t``.
        chunk: Sources per Dijkstra call (memory is ``chunk x n_nodes`` floats).

    Returns:
        ``{t: DataFrame indexed by target node id, columns = groups}``.
    """
    ok = parcel_nodes.notna()
    pos = parcel_nodes[ok].astype("int64").map(rg.index)
    if pos.isna().any():
        raise ValueError("some parcel nodes are not in the graph")
    weights = parcel_weights.loc[ok].fillna(0.0)
    # sum the weights of parcels sharing a node: one Dijkstra per distinct node
    node_w = weights.groupby(pos.to_numpy()).sum()
    src = node_w.index.to_numpy(dtype=np.int64)
    W = node_w.to_numpy(dtype=float)
    tgt = pd.Series(target_nodes).astype("int64").map(rg.index)
    if tgt.isna().any():
        raise ValueError("some target nodes are not in the graph")
    tgt = tgt.to_numpy(dtype=np.int64)
    times = sorted(trip_times)
    cutoff = float(max(times))
    A = reverse_csr(rg)
    acc = {t: np.zeros((len(tgt), W.shape[1])) for t in times}
    logger.info("bounded Dijkstra from %d parcel nodes to %d targets", len(src), len(tgt))
    for i in range(0, len(src), chunk):
        idx = src[i : i + chunk]
        dist = dijkstra(A, directed=True, indices=idx, limit=cutoff)[:, tgt]  # (k, m)
        Wk = W[i : i + chunk]
        for t in times:
            acc[t] += (dist <= t).T.astype(float) @ Wk
    cols = list(parcel_weights.columns)
    index = pd.Index(np.asarray(target_nodes, dtype=np.int64), name="node")
    return {t: pd.DataFrame(acc[t], index=index, columns=cols) for t in times}
