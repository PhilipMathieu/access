# Quick reference

See the "Reproduce v2" section of `README.md` for the full pipeline, in order.

```bash
uv sync                                          # environment (Python 3.13)
uv run python -I src/fetch_inputs.py verify      # check pinned inputs
uv run python -I src/fetch_inputs.py fetch       # download what's missing
uv run python -I -m walk_times.rebuild --help    # walk network and walk times
uv run python -I src/remerge_v2.py results       # v2 results and grid
uv run python -I src/visualization/web_tiles.py all   # web-map tiles
uv run pytest                                    # tests
./docs/serve.sh                                  # serve the web map locally
```

## Key outputs

- `results/v2/results.json`, `grid.csv`: the headline 2x2 tables and the full grid.
- `results/v2/NOTE.md`: the results write-up.
- `results/v2/permanence.csv`: permanent vs park-only access.
- `results/v2-padus/`, `results/v2-padus-osm/`: the park sensitivity runs.
- `docs/data/*.pmtiles`: the tiles for the web map.
