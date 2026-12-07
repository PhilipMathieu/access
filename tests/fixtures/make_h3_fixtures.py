"""Generate ``h3_blocks.geojson``: synthetic census blocks near Portland, ME.

Run from the repo root to regenerate the committed fixture:

    uv run python tests/fixtures/make_h3_fixtures.py

Blocks (GEOID20 ``23005000100100x``):

1. regular rectangle
2. long thin block (1.5 km x 10 m) whose long edge clips the corner of a res-9
   cell between two vertices: no vertex and no cell centre falls in that cell,
   so the old polyfill + vertex sampling misses it
3. MultiPolygon (two separate squares)
4. block with a hole
5. the block filling that hole
6. all-water block with zero population
7. large rural block spanning several res-8 cells

Attributes are synthetic: ``P1_001N`` (population), ``P3_001N`` (18+),
``AC_10_bool``/``AC_30_bool`` (access within 10/30 min), ``TC_bool``
(disadvantaged tract) and ``walk_time_min`` (minimum walk time, minutes).
"""

from pathlib import Path

import geopandas as gpd
import h3
import numpy as np
import shapely
from pyproj import Transformer
from shapely.geometry import MultiPolygon, Polygon, box

UTM = "EPSG:26919"
OUT = Path(__file__).parent / "h3_blocks.geojson"

to_utm = Transformer.from_crs("EPSG:4326", UTM, always_xy=True)
X0, Y0 = to_utm.transform(-70.26, 43.66)  # Portland, ME


def rect(dx, dy, w, h):
    return box(X0 + dx, Y0 + dy, X0 + dx + w, Y0 + dy + h)


def thin_block(res: int = 9) -> tuple[Polygon, str]:
    """A 1.5 km x 10 m strip that clips one corner of a res-9 cell."""
    cell = h3.latlng_to_cell(43.68, -70.30, res)
    clat, clng = h3.cell_to_latlng(cell)
    vlat, vlng = h3.cell_to_boundary(cell)[0]
    c = np.array(to_utm.transform(clng, clat))
    v = np.array(to_utm.transform(vlng, vlat))
    n = (c - v) / np.linalg.norm(c - v)  # vertex -> centre
    d = np.array([-n[1], n[0]])  # along the strip
    p = v + 0.15 * (c - v)  # a point just inside the corner
    half_len, half_w = 750.0, 5.0
    corners = [
        p - half_len * d - half_w * n,
        p + half_len * d - half_w * n,
        p + half_len * d + half_w * n,
        p - half_len * d + half_w * n,
    ]
    return Polygon(corners), cell


def main():
    thin, target_cell = thin_block()
    outer = rect(-2000, -2000, 1200, 1200)
    hole = rect(-1600, -1600, 400, 400)
    geoms = [
        rect(-2000, 1500, 600, 400),
        thin,
        MultiPolygon([rect(1500, 1500, 300, 300), rect(2100, 1800, 300, 300)]),
        Polygon(outer.exterior.coords, [hole.exterior.coords]),
        hole,
        rect(3000, -3000, 3000, 2000),
        rect(-5000, -500, 2500, 1800),
    ]
    attrs = {
        #            pop  18+  AC10 AC30 TC  walk
        "P1_001N": [120, 15, 48, 230, 37, 0, 410],
        "P3_001N": [95, 12, 40, 170, 30, 0, 330],
        "AC_10_bool": [1, 0, 1, 0, 1, 0, 0],
        "AC_30_bool": [1, 1, 1, 1, 1, 0, 0],
        "TC_bool": [1, 1, 0, 0, 1, 0, 1],
        "walk_time_min": [6.0, 22.0, 8.0, 14.0, 4.0, np.nan, 41.0],
    }
    gdf = gpd.GeoDataFrame(
        {"GEOID20": [f"23005000100100{i}" for i in range(1, 8)], **attrs},
        geometry=geoms,
        crs=UTM,
    ).to_crs("EPSG:4326")
    assert shapely.is_valid(gdf.geometry).all()
    gdf.to_file(OUT, driver="GeoJSON")
    print(f"wrote {OUT}; thin block clips res-9 cell {target_cell}")


if __name__ == "__main__":
    main()
