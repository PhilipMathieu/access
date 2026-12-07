"""Snap blocks and conserved parcels to walk-graph nodes (refresh S4).

Method (as ``src/find_centroids.py``, with two documented changes):

* Each polygon is represented by one point and assigned the nearest graph node
  by straight-line distance (``sindex.nearest`` on the node points).
* **Blocks:** the polygon centroid, or, when the centroid falls outside the
  block (crescent or multi-part blocks), ``representative_point()``, which
  shapely guarantees lies inside. *Change:* ``find_centroids.py`` always used
  the centroid.
* **Parcels:** the polygon centroid, as ``find_centroids.py`` does, even when
  it falls outside the parcel (counted and reported).
* *Change:* snapping runs in EPSG:26919 (NAD83 / UTM 19N, the conserved-lands
  CRS) rather than EPSG:3857, so snap distances are true metres. Both CRSs
  are conformal, so the nearest node is the same except for near-ties.
"""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd

SNAP_CRS = "EPSG:26919"


def block_points(polys: gpd.GeoSeries) -> tuple[gpd.GeoSeries, pd.Series]:
    """Centroid, or representative point where the centroid is outside.

    Returns the points and a Series naming the method used per row
    (``"centroid"`` or ``"representative_point"``).
    """
    cent = polys.centroid
    inside = cent.within(polys)
    rep = polys.representative_point()
    points = cent.where(inside, rep)
    method = pd.Series(np.where(inside, "centroid", "representative_point"), index=polys.index)
    return gpd.GeoSeries(points, crs=polys.crs), method


def snap_to_nodes(points: gpd.GeoSeries, nodes: gpd.GeoDataFrame) -> pd.DataFrame:
    """Nearest node id and distance for each point (both in the same projected CRS).

    ``nodes`` is indexed by node id (``ox.graph_to_gdfs(G, edges=False)``).
    Ties are broken by taking the first nearest node.
    """
    if points.crs != nodes.crs:
        raise ValueError(f"CRS mismatch: points {points.crs} vs nodes {nodes.crs}")
    if points.isna().any() or points.is_empty.any():
        raise ValueError("cannot snap null or empty points")
    idx, dist = nodes.sindex.nearest(points, return_all=False, return_distance=True)
    # idx[0] indexes points, idx[1] indexes nodes; return_all=False gives one each
    order = np.argsort(idx[0], kind="stable")
    node_pos = idx[1][order]
    return pd.DataFrame(
        {"node": nodes.index.to_numpy()[node_pos], "snap_m": dist[order]},
        index=points.index,
    )


def snap_distance_summary(snap_m: pd.Series, far_m: float = 500.0) -> dict[str, float]:
    q = snap_m.quantile([0.5, 0.9, 0.95, 0.99]).to_dict()
    return {
        "n": int(snap_m.size),
        "mean_m": float(snap_m.mean()),
        "median_m": float(q[0.5]),
        "p90_m": float(q[0.9]),
        "p95_m": float(q[0.95]),
        "p99_m": float(q[0.99]),
        "max_m": float(snap_m.max()),
        f"n_over_{int(far_m)}m": int((snap_m > far_m).sum()),
        "n_over_1000m": int((snap_m > 1000).sum()),
    }


def component_sizes(component: pd.Series) -> pd.Series:
    """Nodes in each node's component (``component``: node id -> component id)."""
    return component.map(component.value_counts()).astype("int64")


def snap_targets(
    nodes: gpd.GeoDataFrame, component: pd.Series, min_nodes: int | None
) -> gpd.GeoDataFrame:
    """The nodes that blocks and parcels may snap to (refresh S5b).

    With ``min_nodes``, only nodes in weakly connected components of at least
    ``min_nodes`` nodes: real islands keep their own network, small fragments
    are ignored. ``component`` maps node id -> component id for every node in
    ``nodes``. ``None`` keeps every node.
    """
    if min_nodes is None:
        return nodes
    if min_nodes < 1:
        raise ValueError(f"min_nodes must be >= 1, got {min_nodes}")
    missing = nodes.index.difference(component.index)
    if len(missing):
        raise ValueError(f"{len(missing)} nodes have no component")
    size = component_sizes(component).reindex(nodes.index)
    keep = nodes.loc[size.to_numpy() >= min_nodes]
    if keep.empty:
        raise ValueError(f"no component has {min_nodes} or more nodes")
    return keep
