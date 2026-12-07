"""Walk-time modules.

The current path is ``walk_times.rebuild`` (snap, times, acres; see its
docstring) on ``multisource.ReverseTimeGraph``. The old per-block bounded
Dijkstra (``walk_times.calculate`` / ``walk_times.algorithms``), which read an
arbitrary one of each pair of parallel edges (S4 report, open question 1), and
``src/find_centroids.py`` were removed in refresh S7.
"""
