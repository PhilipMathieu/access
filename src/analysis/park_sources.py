#!/usr/bin/env python3
"""Park sources head to head (refresh S7e, decision 15).

Compares candidate park layers with the Maine conserved-lands layer, using
OpenStreetMap parks as the yardstick:

* **coverage**: the share of OSM parks (``leisure=park``, ``recreation_ground``,
  ``common``, ``dog_park``) and, separately, of OSM playgrounds that a layer
  covers, where a park counts as covered when at least half of its area lies
  inside the union of the layer's polygons. Reported by count and by acres.
* **additions**: what each source adds beyond conserved lands (the part of each
  source polygon outside the conserved-lands union): acres, polygons, the
  largest additions per town and their access group.
* **reach**: a rough Euclidean proxy, *not* a walk-time result: the share of
  residents (2020 ``P1_001N``) in blocks whose representative point is within
  800 m straight-line distance of a layer's accessible polygons, for everyone
  and for CEJST 2.0-disadvantaged residents.

Every source's own access field is mapped to three groups: ``allowed``,
``none`` and ``unknown`` (see :data:`ACCESS_GROUPS` and the ``*_access``
functions). Maine conserved-lands text follows the committed pipeline mapping
(``data/reference/pub_access_mapping.csv``): "land owner permission required"
is ``none``, other "restricted" values are ``unknown``. PAD-US "Restricted"
(permit, registration or variable hours) is ``unknown``.

Candidate sources: NE Protected Open Space v1.2, PAD-US 4.1 (Fee, Maine) and
TPL ParkServe (May 2026 download, Maine rows; downloaded by hand because tpl.org
refuses automated clients). ParkServe is also compared with CL + PAD-US, whose
local parks are ParkServe's 2023 data share.

Usage::

    uv run python -I src/analysis/park_sources.py --out results/S7e

Nothing here feeds the walk-time pipeline, ``ejblocks`` or the headline.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from config.inputs import (  # noqa: E402
    CONSERVED_LANDS_INPUT,
    COUSUB_INPUT,
    NEPOS_INPUT,
    NEPOS_LAYER,
    NEPOS_MEMBER,
    OSM_INPUT,
    PADUS_INPUT,
    PARKSERVE_INPUT,
    PARKSERVE_MEMBER,
    PARKSERVE_STATE,
    input_path,
)

CRS = "EPSG:26919"
M2_PER_ACRE = 4046.8564224
COVER_THRESHOLD = 0.5
REACH_M = 800.0
TOWNS = ("South Portland", "Portland", "Lewiston", "Auburn", "Bangor", "Augusta", "Biddeford")
STATEWIDE = "Maine"
TOP_N = 15
CACHE_DIR = REPO / "data" / "park_sources"
EJBLOCKS = REPO / "data" / "ejblocks" / "2026-12-06" / "ejblocks.parquet"

ACCESS_GROUPS = ("allowed", "none", "unknown")
PARK_KINDS = ("park", "recreation_ground", "common", "dog_park")
PLAYGROUND_KINDS = ("playground",)
# Passed to ``osmium tags-filter``; same filter as the orchestrator's check.
OSM_FILTERS = (
    "wr/leisure=park,nature_reserve,common,recreation_ground,playground,dog_park,garden",
    "wr/boundary=protected_area",
)
SOURCES = ("nepos", "padus", "parkserve")
SOURCE_LABELS = {
    "cl": "Conserved lands",
    "nepos": "NE POS v1.2",
    "padus": "PAD-US 4.1 (Fee)",
    "parkserve": "ParkServe 2026-05",
    "osm": "OSM parks",
}


# ------------------------------------------------------------- access mapping

_PADUS_CODES = {
    "OA": "allowed",
    "OPEN ACCESS": "allowed",
    "RA": "unknown",  # restricted: permit or permission needed
    "RESTRICTED ACCESS": "unknown",
    "XA": "none",
    "CLOSED": "none",
    "UK": "unknown",
    "UNKNOWN": "unknown",
}
# Values that carry no access information at all (NE POS fills empty source
# columns with these); they fall through to the next source column.
_NO_INFO = {"", "NA", "NO SUCH INFO IN CBI"}


def _clean(value) -> str | None:
    if value is None or (isinstance(value, float) and np.isnan(value)) or value is pd.NA:
        return None
    s = str(value).strip()
    return None if s.upper() in _NO_INFO else s


def padus_access(value) -> str | None:
    """PAD-US ``Pub_Access`` (code or label) to an access group.

    Open -> allowed; Closed -> none; Restricted and Unknown -> unknown.
    Returns ``None`` when the value holds no information (null, blank, "NA").
    Any other value raises ``ValueError``.
    """
    s = _clean(value)
    if s is None:
        return None
    try:
        return _PADUS_CODES[s.upper()]
    except KeyError:
        raise ValueError(f"unmapped PAD-US access value {value!r}") from None


def maine_text_access(value) -> str | None:
    """Maine conserved-lands style ``PUB_ACCESS`` free text to an access group.

    Follows the committed pipeline mapping: "Allowed ..." and the layer's
    default "Contact landowner ..." are allowed (decided 2026-12-06); "No
    public access" / "Not allowed ..." / "Private" / "Restricted - land owner
    permission required" are none; "Restricted to
    trail area only" and "Water access" are allowed; other "Restricted ...",
    "Easement ROW", "Guaranteed Vehicle Access" and "Unknown" are unknown. ``None`` when there is no information.
    """
    s = _clean(value)
    if s is None:
        return None
    low = s.lower()
    if low.replace(" ", "").startswith("restricted-land"):
        return "none"  # "land owner permission required": none in the pipeline mapping
    if low.startswith(("no public access", "not allowed", "private")):
        return "none"
    if low.startswith(("allow", "contact landowner", "water access", "restricted to trail")):
        return "allowed"
    if low.startswith(("restricted", "unknown", "easement row", "guaranteed vehicle")):
        return "unknown"
    raise ValueError(f"unmapped access text {value!r}")


def nepos_access(row: dict | pd.Series) -> str:
    """NE POS v1.2 access group from its per-source access columns.

    NE POS has no aggregate access field. The Maine state column
    (``Access_StateGIS``, the conserved-lands text circa May 2021) is used
    first, then ``Access_PADUS``, then ``Access_NCED``; all empty -> unknown.
    """
    for col, fn in (
        ("Access_StateGIS", maine_text_access),
        ("Access_PADUS", padus_access),
        ("Access_NCED", padus_access),
    ):
        group = fn(row.get(col))
        if group is not None:
            return group
    return "unknown"


# ParkServe_Fields.xlsx (in the 2026-05 download), "ParkServe Field Domains":
# 1 No Access, 2 Unknown Access, 3 Open Access, 4 Restricted Access ("restricted
# to the point it is not considered publicly accessible").
_PARKSERVE_CODES = {"1": "none", "2": "unknown", "3": "allowed", "4": "none"}


def parkserve_access(value) -> str:
    """ParkServe ``Park_Access`` code to an access group.

    3 (Open Access) -> allowed; 1 (No Access) and 4 (Restricted, "not
    considered publicly accessible") -> none; 2 (Unknown) and null -> unknown.
    ParkServe's documentation says analyses should use only code 3.
    """
    s = _clean(value)
    if s is None:
        return "unknown"
    code = s.split("-", 1)[0].strip().removesuffix(".0")
    try:
        return _PARKSERVE_CODES[code]
    except KeyError:
        raise ValueError(f"unmapped ParkServe access value {value!r}") from None


def osm_access(other_tags) -> str:
    """OSM ``access`` tag (from GDAL's ``other_tags``): private/no -> none, else allowed."""
    s = _clean(other_tags) or ""
    for part in s.split('","'):
        key, _, val = part.strip('"').partition('"=>"')
        if key == "access":
            return "none" if val.strip('"') in ("private", "no") else "allowed"
    return "allowed"


def conserved_access(values: pd.Series) -> pd.Series:
    """Conserved-lands access group from the committed pipeline mapping CSV."""
    from merging.pub_access import access_class, load_pub_access_mapping

    cls = access_class(values, load_pub_access_mapping())
    return cls.replace({"restricted": "unknown"})


# ---------------------------------------------------------------- geometry


def polygonal(geoms: Iterable) -> np.ndarray:
    """Valid polygonal geometries (lines and points from ``make_valid`` dropped)."""
    out = []
    for g in shapely.make_valid(np.asarray(list(geoms), dtype=object)):
        if g is None or g.is_empty:
            out.append(shapely.Polygon())
            continue
        parts = [p for p in shapely.get_parts(g) if p.geom_type in ("Polygon", "MultiPolygon")]
        out.append(shapely.union_all(parts) if parts else shapely.Polygon())
    return np.asarray(out, dtype=object)


def coverage_share(targets: Sequence, layer: Sequence) -> np.ndarray:
    """Share of each target's area inside the union of ``layer`` polygons.

    Overlapping layer polygons are unioned per target, so overlaps are not
    counted twice. Targets with zero area get 0.
    """
    targets = np.asarray(targets, dtype=object)
    layer = np.asarray(layer, dtype=object)
    share = np.zeros(len(targets))
    if len(targets) == 0 or len(layer) == 0:
        return share
    tree = shapely.STRtree(layer)
    t_idx, l_idx = tree.query(targets, predicate="intersects")
    order = np.argsort(t_idx, kind="stable")
    t_idx, l_idx = t_idx[order], l_idx[order]
    bounds = np.flatnonzero(np.diff(t_idx)) + 1
    for ts, ls in zip(np.split(t_idx, bounds), np.split(l_idx, bounds), strict=True):
        if not len(ts):
            continue
        t = targets[ts[0]]
        if t.area <= 0:
            continue
        inside = shapely.intersection(t, shapely.union_all(layer[ls]))
        share[ts[0]] = min(inside.area / t.area, 1.0)
    return share


def outside_parts(source: Sequence, base: Sequence) -> np.ndarray:
    """Each source polygon minus the union of the ``base`` polygons it touches."""
    source = np.asarray(source, dtype=object)
    base = np.asarray(base, dtype=object)
    out = source.copy()
    if len(source) == 0 or len(base) == 0:
        return out
    tree = shapely.STRtree(base)
    s_idx, b_idx = tree.query(source, predicate="intersects")
    order = np.argsort(s_idx, kind="stable")
    s_idx, b_idx = s_idx[order], b_idx[order]
    bounds = np.flatnonzero(np.diff(s_idx)) + 1
    for ss, bs in zip(np.split(s_idx, bounds), np.split(b_idx, bounds), strict=True):
        if len(ss):
            out[ss[0]] = shapely.difference(source[ss[0]], shapely.union_all(base[bs]))
    return out


def within_distance(points: Sequence, polys: Sequence, distance: float) -> np.ndarray:
    """Boolean per point: within ``distance`` of any polygon."""
    points = np.asarray(points, dtype=object)
    hit = np.zeros(len(points), dtype=bool)
    polys = np.asarray(polys, dtype=object)
    if len(points) == 0 or len(polys) == 0:
        return hit
    p_idx, _ = shapely.STRtree(polys).query(points, predicate="dwithin", distance=distance)
    hit[np.unique(p_idx)] = True
    return hit


def coverage_summary(acres: np.ndarray, share: np.ndarray, threshold=COVER_THRESHOLD) -> dict:
    """Counts and acres of targets with ``share >= threshold``."""
    acres = np.asarray(acres, dtype=float)
    covered = np.asarray(share) >= threshold
    n, ac = len(acres), float(acres.sum())
    return {
        "n": n,
        "n_covered": int(covered.sum()),
        "pct_n": round(100 * covered.sum() / n, 1) if n else np.nan,
        "acres": round(ac, 1),
        "acres_covered": round(float(acres[covered].sum()), 1),
        "pct_acres": round(100 * acres[covered].sum() / ac, 1) if ac else np.nan,
    }


# ------------------------------------------------------------------ loading


def _acres(gdf: gpd.GeoDataFrame) -> pd.Series:
    return gdf.geometry.area / M2_PER_ACRE


def load_towns() -> gpd.GeoDataFrame:
    towns = gpd.read_file(f"zip://{input_path(COUSUB_INPUT)}").to_crs(CRS)
    return towns[["GEOID", "NAME", "geometry"]]


def load_conserved() -> gpd.GeoDataFrame:
    cl = gpd.read_parquet(input_path(CONSERVED_LANDS_INPUT)).to_crs(CRS)
    out = gpd.GeoDataFrame(
        {
            "name": cl["PARCEL_NAME"].fillna(cl["PROJECT"]),
            "owner": cl["HOLD1_NAME"],
            "access": conserved_access(cl["PUB_ACCESS"]).to_numpy(),
            "access_raw": cl["PUB_ACCESS"],
        },
        geometry=polygonal(cl.geometry),
        crs=CRS,
    )
    return out[~out.geometry.is_empty].reset_index(drop=True)


def load_nepos() -> gpd.GeoDataFrame:
    path = f"zip://{input_path(NEPOS_INPUT)}!{NEPOS_MEMBER}"
    cols = [
        "State",
        "Agg_AreaName",
        "Agg_FeeOwner",
        "Agg_OrgType",
        "Agg_FeeEase",
        "Access_StateGIS",
        "Access_PADUS",
        "Access_NCED",
    ]
    d = gpd.read_file(path, layer=NEPOS_LAYER, columns=cols, where="State = 'ME'")
    d = d.to_crs(CRS)
    out = gpd.GeoDataFrame(
        {
            "name": d["Agg_AreaName"],
            "owner": d["Agg_FeeOwner"],
            "owner_type": d["Agg_OrgType"],
            "fee_ease": d["Agg_FeeEase"],
            "access": [nepos_access(r) for r in d[cols[5:]].to_dict("records")],
            "access_raw": d["Access_StateGIS"].fillna(d["Access_PADUS"]).fillna(d["Access_NCED"]),
        },
        geometry=polygonal(d.geometry),
        crs=CRS,
    )
    return out[~out.geometry.is_empty].reset_index(drop=True)


def load_padus() -> gpd.GeoDataFrame:
    d = gpd.read_parquet(input_path(PADUS_INPUT)).to_crs(CRS)
    out = gpd.GeoDataFrame(
        {
            "name": d["Unit_Nm"],
            "owner": d["Loc_Own"].fillna(d["Own_Name"]),
            "owner_type": d["Mang_Type"],
            "designation": d["Des_Tp"],
            "access": [padus_access(v) or "unknown" for v in d["Pub_Access"]],
            "access_raw": d["Pub_Access"],
            "src_date": d["Src_Date"],
        },
        geometry=polygonal(d.geometry),
        crs=CRS,
    )
    return out[~out.geometry.is_empty].reset_index(drop=True)


def load_parkserve() -> gpd.GeoDataFrame:
    """ParkServe park polygons in Maine, read straight from the zip (no extraction)."""
    import pyogrio

    path = f"/vsizip/{input_path(PARKSERVE_INPUT)}/{PARKSERVE_MEMBER}"
    d = pyogrio.read_dataframe(path, where=f"Park_State = '{PARKSERVE_STATE}'")
    d = d.to_crs(CRS)
    out = gpd.GeoDataFrame(
        {
            "name": d["Park_Name"],
            "owner": d["Park_Local"],
            "owner_type": d["Park_Owner"],
            "designation": d["Park_Desig"],
            "access": [parkserve_access(v) for v in d["Park_Acces"]],
            "access_raw": d["Park_Acces"],
            "place": d["Park_Place"],
        },
        geometry=polygonal(d.geometry),
        crs=CRS,
    )
    return out[~out.geometry.is_empty].reset_index(drop=True)


def osm_extract(refresh: bool = False) -> Path:
    """Park-like OSM features filtered from the pinned extract with osmium (cached)."""
    src = input_path(OSM_INPUT)
    out = CACHE_DIR / f"{src.stem.removesuffix('.osm')}_parks.osm.pbf"
    if out.exists() and not refresh:
        return out
    if shutil.which("osmium") is None:
        raise RuntimeError("osmium (osmium-tool) is needed to filter the OSM extract")
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["osmium", "tags-filter", "--overwrite", "-o", str(out), str(src), *OSM_FILTERS]
    subprocess.run(cmd, check=True)
    return out


def load_osm(refresh: bool = False) -> gpd.GeoDataFrame:
    """OSM park-like polygons in ``CRS`` with ``kind`` (leisure, else boundary)."""
    d = gpd.read_file(osm_extract(refresh), layer="multipolygons")
    leisure = d["leisure"].fillna("")
    kind = leisure.where(leisure != "", d["boundary"].fillna(""))
    d = d.assign(kind=kind)[kind != ""].to_crs(CRS)
    key = "r" + d["osm_id"].fillna("").astype(str) + "w" + d["osm_way_id"].fillna("").astype(str)
    out = gpd.GeoDataFrame(
        {
            "osm_key": key.to_numpy(),
            "name": d["name"].to_numpy(),
            "kind": d["kind"].to_numpy(),
            "access": [osm_access(t) for t in d["other_tags"]],
        },
        geometry=polygonal(d.geometry),
        crs=CRS,
    )
    return out[~out.geometry.is_empty].drop_duplicates("osm_key").reset_index(drop=True)


def load_blocks() -> gpd.GeoDataFrame:
    b = gpd.read_parquet(EJBLOCKS, columns=["GEOID20", "P1_001N", "DISADV_CEJST2", "geometry"])
    b = b.to_crs(CRS)
    pts = shapely.point_on_surface(b.geometry.to_numpy())
    return gpd.GeoDataFrame(
        {
            "GEOID20": b["GEOID20"],
            "pop": b["P1_001N"].fillna(0).astype(int),
            "disadv": b["DISADV_CEJST2"].fillna(False).astype(bool),
        },
        geometry=pts,
        crs=CRS,
    )


def assign_town(gdf: gpd.GeoDataFrame, towns: gpd.GeoDataFrame) -> pd.Series:
    """Town NAME at each feature's representative point (NaN outside the named towns)."""
    pts = gpd.GeoDataFrame(geometry=shapely.point_on_surface(gdf.geometry.to_numpy()), crs=CRS)
    pts.index = gdf.index
    hit = pts.sjoin(towns[["NAME", "geometry"]], predicate="within", how="left")
    return hit.loc[~hit.index.duplicated(), "NAME"].reindex(gdf.index)


# ---------------------------------------------------------------- measures


# Unions compared besides each layer alone ("cl" is conserved lands).
UNIONS = (
    ("cl", "nepos"),
    ("cl", "padus"),
    ("cl", "parkserve"),
    ("cl", "nepos", "padus"),
    ("cl", "padus", "parkserve"),
)


def layer_sets(cl, sources: dict[str, gpd.GeoDataFrame]) -> dict[str, gpd.GeoDataFrame]:
    """The layers compared: conserved lands, each source, and the unions in :data:`UNIONS`."""
    parts = {"cl": cl, **sources}
    sets = dict(parts)
    for combo in UNIONS:
        if all(k in parts for k in combo):
            sets["+".join(combo)] = pd.concat([parts[k] for k in combo], ignore_index=True)
    return sets


def label(key: str) -> str:
    return " + ".join(SOURCE_LABELS.get(k, k) for k in key.split("+"))


def coverage_table(osm, sets, areas: dict[str, np.ndarray]) -> pd.DataFrame:
    """Coverage of OSM parks and playgrounds by each layer, per area."""
    rows = []
    groups = {
        "parks": osm[osm["kind"].isin(PARK_KINDS)],
        "playgrounds": osm[osm["kind"].isin(PLAYGROUND_KINDS)],
    }
    for target, t in groups.items():
        acres = _acres(t).to_numpy()
        for key, layer in sets.items():
            share = coverage_share(t.geometry.to_numpy(), layer.geometry.to_numpy())
            for area, mask in areas.items():
                m = mask[t.index.to_numpy()]
                rows.append(
                    {
                        "area": area,
                        "target": target,
                        "layer": key,
                        "layer_label": label(key),
                        **coverage_summary(acres[m], share[m]),
                    }
                )
    return pd.DataFrame(rows)


def additions(
    cl, sources, towns, areas_order, base_key: str = "cl"
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """What each source adds beyond a base layer: per-area totals and the largest additions.

    ``cl`` is the base layer (conserved lands, or a union such as CL + PAD-US);
    ``base_key`` names it in the output.
    """
    cl_geoms = cl.geometry.to_numpy()
    summary, top = [], []
    for key, gdf in sources.items():
        add = gdf.copy()
        add["geometry"] = polygonal(outside_parts(gdf.geometry.to_numpy(), cl_geoms))
        add["acres_total"] = _acres(gdf)
        add["acres_added"] = _acres(add)
        add["share_outside"] = np.where(
            add["acres_total"] > 0, add["acres_added"] / add["acres_total"], 0
        )
        # A polygon is an addition when at least half of it lies outside conserved lands.
        add = add[(add["share_outside"] > 1 - COVER_THRESHOLD) & (add["acres_added"] > 0)].copy()
        add["town"] = assign_town(add, towns)
        for area in areas_order:
            a = add if area == STATEWIDE else add[add["town"] == area]
            # Acres from the union of the added parts, so overlapping polygons count once.
            union_ac = (
                shapely.union_all(a.geometry.to_numpy()).area / M2_PER_ACRE if len(a) else 0.0
            )
            row = {
                "area": area,
                "base": base_key,
                "source": key,
                "source_label": label(key),
                "polygons_added": len(a),
                "acres_added": round(union_ac, 1),
            }
            for g in ACCESS_GROUPS:
                ag = a[a["access"] == g]
                row[f"polygons_{g}"] = len(ag)
                row[f"acres_{g}"] = round(
                    shapely.union_all(ag.geometry.to_numpy()).area / M2_PER_ACRE
                    if len(ag)
                    else 0.0,
                    1,
                )
            if area != STATEWIDE:
                t = a.sort_values("acres_added", ascending=False).head(TOP_N)
                row[f"top{TOP_N}_allowed"] = int((t["access"] == "allowed").sum())
                for rank, r in enumerate(t.itertuples(), 1):
                    top.append(
                        {
                            "area": area,
                            "base": base_key,
                            "source": key,
                            "rank": rank,
                            "name": r.name,
                            "owner": r.owner,
                            "owner_type": getattr(r, "owner_type", None),
                            "acres_added": round(r.acres_added, 2),
                            "acres_polygon": round(r.acres_total, 2),
                            "access": r.access,
                            "access_raw": r.access_raw,
                        }
                    )
            summary.append(row)
    return pd.DataFrame(summary), pd.DataFrame(top)


def reach_table(
    blocks, reach_layers: dict[str, gpd.GeoDataFrame], block_area: dict[str, np.ndarray]
) -> pd.DataFrame:
    """Share of residents within ``REACH_M`` (straight line) of each layer's accessible polygons."""
    rows = []
    pts = blocks.geometry.to_numpy()
    pop = blocks["pop"].to_numpy()
    dis = blocks["disadv"].to_numpy()
    for key, (layer, groups) in reach_layers.items():
        acc = layer[layer["access"].isin(groups)]
        hit = within_distance(pts, acc.geometry.to_numpy(), REACH_M)
        for area, m in block_area.items():
            tot, tot_d = pop[m].sum(), pop[m & dis].sum()
            rows.append(
                {
                    "area": area,
                    "layer": key,
                    "access_groups": "+".join(groups),
                    "residents": int(tot),
                    "pct_reached": round(100 * pop[m & hit].sum() / tot, 1) if tot else np.nan,
                    "residents_cejst2": int(tot_d),
                    "pct_reached_cejst2": round(100 * pop[m & dis & hit].sum() / tot_d, 1)
                    if tot_d
                    else np.nan,
                }
            )
    return pd.DataFrame(rows)


# ------------------------------------------------------------------- figure


ACCESS_COLOURS = {"allowed": "#2f7d4a", "unknown": "#9ccc9c", "none": "#b0b0b0"}
OSM_EDGE = "#d95f02"


def figure(
    path: Path, panels: dict[str, gpd.GeoDataFrame], osm_parks, towns=("South Portland", "Lewiston")
):
    """Small multiples: rows = towns, columns = layers; OSM parks outlined on every panel."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch

    from visualization import reference_layers as ref

    ncol = len(panels)
    fig, axes = plt.subplots(len(towns), ncol, figsize=(3.2 * ncol, 3.4 * len(towns)), dpi=200)
    for i, town in enumerate(towns):
        bounds = ref.town_frame([town], buffer_m=500.0, aspect=1.0)
        xmin, ymin, xmax, ymax = bounds
        for j, (key, gdf) in enumerate(panels.items()):
            ax = axes[i, j]
            if key != "osm":
                sub = gdf.cx[xmin:xmax, ymin:ymax]
                for g in ("none", "unknown", "allowed"):
                    s = sub[sub["access"] == g]
                    if len(s):
                        s.plot(ax=ax, color=ACCESS_COLOURS[g], linewidth=0, zorder=1)
            o = osm_parks.cx[xmin:xmax, ymin:ymax]
            if key == "osm":
                o.plot(ax=ax, color=ACCESS_COLOURS["allowed"], linewidth=0, zorder=1)
            o.boundary.plot(ax=ax, color=OSM_EDGE, linewidth=0.6, zorder=2)
            ref.draw_reference_layers(ax, ["towns", "water"], scale="inset", bounds=bounds)
            ax.set_xlim(xmin, xmax)
            ax.set_ylim(ymin, ymax)
            ax.set_aspect("equal")
            ax.set_xticks([])
            ax.set_yticks([])
            ax.set_xlabel("")
            ax.set_ylabel(town if j == 0 else "", fontsize=10)
            ref.label_towns(ax, [town], fontsize=7, bounds=bounds)
            for s in ax.spines.values():
                s.set_linewidth(0.4)
            if i == 0:
                ax.set_title(SOURCE_LABELS.get(key, key), fontsize=10)
    handles = [Patch(color=c, label=f"Access: {g}") for g, c in ACCESS_COLOURS.items()]
    handles.append(
        Line2D([], [], color=OSM_EDGE, linewidth=1, label="OSM park / playground outline")
    )
    fig.legend(handles=handles, loc="lower center", ncol=len(handles), fontsize=8, frameon=False)
    fig.suptitle("Park sources in South Portland and Lewiston", fontsize=11)
    fig.tight_layout(rect=(0, 0.05, 1, 0.97))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path)
    plt.close(fig)


# ---------------------------------------------------------------------- CLI


def run(out: Path, towns_wanted: Sequence[str] = TOWNS, refresh_osm: bool = False) -> dict:
    towns = load_towns()
    named = towns[towns["NAME"].isin(towns_wanted)]
    counts = named["NAME"].value_counts()
    if set(counts.index) != set(towns_wanted) or (counts > 1).any():
        raise ValueError(f"town names must match one county subdivision each: {counts.to_dict()}")
    areas_order = [*towns_wanted, STATEWIDE]

    cl = load_conserved()
    sources = {"nepos": load_nepos(), "padus": load_padus(), "parkserve": load_parkserve()}
    osm = load_osm(refresh_osm)
    osm["town"] = assign_town(osm, named)
    osm = osm[assign_town(osm, towns).notna()].copy()  # inside Maine
    osm_areas = {a: (osm["town"] == a).to_numpy() for a in towns_wanted}
    osm_areas[STATEWIDE] = np.ones(len(osm), dtype=bool)
    # index positions for the masks
    osm = osm.reset_index(drop=True)

    sets = layer_sets(cl, sources)
    cov = coverage_table(osm, sets, osm_areas)
    add_sum, add_top = additions(cl, sources, named, areas_order)
    # What ParkServe 2026 adds beyond CL + PAD-US 4.1 (whose local parks are ParkServe 2023).
    s2, t2 = additions(
        sets["cl+padus"], {"parkserve": sources["parkserve"]}, named, areas_order, "cl+padus"
    )
    add_sum = pd.concat([add_sum, s2], ignore_index=True)
    add_top = pd.concat([add_top, t2], ignore_index=True)

    blocks = load_blocks()
    btown = assign_town(blocks, named)
    block_area = {a: (btown == a).to_numpy() for a in towns_wanted}
    block_area[STATEWIDE] = np.ones(len(blocks), dtype=bool)
    osm_parks = osm[osm["kind"].isin(PARK_KINDS + PLAYGROUND_KINDS)]
    reach_layers = {}
    for key, layer in {
        **sets,
        "osm": osm_parks,
        "cl+osm": pd.concat([cl, osm_parks], ignore_index=True),
    }.items():
        reach_layers[f"{key}|allowed"] = (layer, ("allowed",))
        reach_layers[f"{key}|allowed+unknown"] = (layer, ("allowed", "unknown"))
    reach = reach_table(blocks, reach_layers, block_area)
    reach[["layer", "access_groups"]] = reach["layer"].str.split("|", expand=True)
    reach.insert(2, "layer_label", reach["layer"].map(label))

    out.mkdir(parents=True, exist_ok=True)
    cov.to_csv(out / "coverage.csv", index=False)
    add_top.to_csv(out / "additions_top.csv", index=False)
    add_sum.to_csv(out / "additions_summary.csv", index=False)
    reach.to_csv(out / "reach.csv", index=False)
    figure(out / "park_sources_sp_lewiston.png", {"cl": cl, "osm": osm_parks, **sources}, osm_parks)

    facts = {
        "conserved_polygons": len(cl),
        "nepos_polygons_me": len(sources["nepos"]),
        "padus_polygons_me": len(sources["padus"]),
        "parkserve_polygons_me": len(sources["parkserve"]),
        "parkserve_access": sources["parkserve"]["access"].value_counts().to_dict(),
        "parkserve_owner_type": sources["parkserve"]["owner_type"].value_counts().to_dict(),
        "parkserve_designation": sources["parkserve"]["designation"].value_counts().to_dict(),
        "osm_parks": int(osm["kind"].isin(PARK_KINDS).sum()),
        "osm_playgrounds": int(osm["kind"].isin(PLAYGROUND_KINDS).sum()),
        "padus_src_date_top": sources["padus"]["src_date"].value_counts().head(5).to_dict(),
        "nepos_access": sources["nepos"]["access"].value_counts().to_dict(),
        "padus_access": sources["padus"]["access"].value_counts().to_dict(),
        "cl_access": cl["access"].value_counts().to_dict(),
    }
    pd.Series(facts, dtype=object).to_json(out / "facts.json", indent=2)
    return facts


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--out", type=Path, default=REPO / "results" / "S7e")
    p.add_argument("--towns", nargs="*", default=list(TOWNS))
    p.add_argument("--refresh-osm", action="store_true", help="re-run the osmium filter")
    args = p.parse_args(argv)
    facts = run(args.out, args.towns, args.refresh_osm)
    for k, v in facts.items():
        print(f"{k}: {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
