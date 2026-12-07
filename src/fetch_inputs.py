#!/usr/bin/env python3
"""Fetch and verify the pinned analysis inputs listed in ``data/manifest.toml``.

Every input the pipeline reads is one ``[[input]]`` entry in the manifest with
its source URL, SHA-256, size, retrieval date, licence and whether it can be
fetched again (``refetchable``). Downloads go to dated folders under
``data/raw/<source>/<YYYY-MM-DD>/``; nothing in ``data/raw`` is committed.

Subcommands::

    uv run python -I src/fetch_inputs.py verify            # check every entry
    uv run python -I src/fetch_inputs.py fetch [NAME ...]  # download missing entries
    uv run python -I src/fetch_inputs.py conserved-lands   # new FeatureServer snapshot
    uv run python -I src/fetch_inputs.py census            # 2020 PL block pull
    uv run python -I src/fetch_inputs.py tiger-reference   # TIGER 2020 towns + area water
    uv run python -I src/fetch_inputs.py park-sources      # NE POS v1.2 + PAD-US 4.1 (S7e)

``verify`` and ``fetch`` exit non-zero if any entry is missing or its size or
SHA-256 differs from the manifest. ``conserved-lands`` and ``census`` create a
new dated snapshot and record it in the manifest (and, for conserved lands, in
``data/data_source_metadata.json``).

This script reads downloads, so run it with ``python -I``. It imports only the
standard library plus ``requests``, ``pandas`` and ``geopandas``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import tomllib
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import requests

REPO = Path(__file__).resolve().parent.parent
MANIFEST_PATH = REPO / "data" / "manifest.toml"
METADATA_PATH = REPO / "data" / "data_source_metadata.json"

CONSERVED_LANDS_LAYER = (
    "https://services1.arcgis.com/RbMX0mRVOFNTdLzd/arcgis/rest/services/"
    "Maine_Conserved_Lands_All/FeatureServer/0"
)
CONSERVED_LANDS_NAME = "conserved_lands"
CONSERVED_LANDS_SR = 26919

CENSUS_PL_URL = "https://api.census.gov/data/2020/dec/pl"
CENSUS_PL_FIELDS = ["GEO_ID", "P1_001N", "P1_003N", "P2_001N", "P2_002N", "P3_001N"]
CENSUS_PL_NAME = "census_pl2020_blocks"

USER_AGENT = "access-analysis-fetch/1.0"

FIELD_ORDER = [
    "name",
    "path",
    "url",
    "sha256",
    "size",
    "retrieved",
    "licence",
    "refetchable",
    "kind",
    "notes",
]

MANIFEST_HEADER = """\
# Pinned inputs for the Maine access analysis (refresh v2).
#
# One [[input]] table per input. `path` is relative to the repository root;
# everything under data/raw/ is downloaded and gitignored. Check with
#   uv run python -I src/fetch_inputs.py verify
# and download missing refetchable entries with
#   uv run python -I src/fetch_inputs.py fetch
# Entries with refetchable = false cannot be downloaded again (the source is
# gone or changes in place): keep the local file and stage it for upload.
# `kind` says how `fetch` gets the file: "http" (plain GET of `url`),
# "census_api" (GET of `url` plus the CENSUS_API_KEY from .env), "snapshot"
# (made by a subcommand of fetch_inputs.py; not refetchable), or "manual"
# (download by hand in a browser; `fetch` prints instructions).
#
# This file is written by src/fetch_inputs.py; edits by hand are fine but keep
# the layout (comments other than this header are not kept).
"""

MANIFEST_FOOTER = ""


class ManifestError(Exception):
    """A manifest entry is missing, malformed or does not match its file."""


class CountMismatchError(Exception):
    """The paged download does not match the service's record count."""


# ------------------------------------------------------------------ manifest


def load_manifest(path: Path = MANIFEST_PATH) -> list[dict[str, Any]]:
    """Return the manifest's ``[[input]]`` entries in file order."""
    with open(path, "rb") as fh:
        data = tomllib.load(fh)
    entries: list[dict[str, Any]] = list(data.get("input", []))
    names = [e.get("name") for e in entries]
    for e in entries:
        for key in ("name", "path", "sha256", "size", "refetchable"):
            if key not in e:
                raise ManifestError(f"entry {e.get('name')!r} lacks {key!r}")
    dupes = {n for n in names if names.count(n) > 1}
    if dupes:
        raise ManifestError(f"duplicate entry names: {sorted(dupes)}")
    return entries


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        # JSON string escapes are valid TOML basic-string escapes.
        return json.dumps(value, ensure_ascii=True)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    raise TypeError(f"unsupported manifest value {value!r}")


def dump_manifest(entries: list[dict[str, Any]]) -> str:
    """Serialize entries as TOML (header, one ``[[input]]`` table each, footer)."""
    parts = [MANIFEST_HEADER]
    for entry in entries:
        keys = [k for k in FIELD_ORDER if k in entry]
        keys += sorted(k for k in entry if k not in FIELD_ORDER)
        lines = ["", "[[input]]"]
        lines += [f"{k} = {_toml_value(entry[k])}" for k in keys]
        parts.append("\n".join(lines) + "\n")
    parts.append(MANIFEST_FOOTER)
    return "".join(parts)


def write_manifest(entries: list[dict[str, Any]], path: Path = MANIFEST_PATH) -> None:
    text = dump_manifest(entries)
    tomllib.loads(text)  # round-trip check before writing
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def upsert_entry(entry: dict[str, Any], path: Path = MANIFEST_PATH) -> None:
    """Replace the entry with the same name, or append it."""
    entries = load_manifest(path) if path.exists() else []
    for i, e in enumerate(entries):
        if e["name"] == entry["name"]:
            entries[i] = entry
            break
    else:
        entries.append(entry)
    write_manifest(entries, path)


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while block := fh.read(chunk):
            h.update(block)
    return h.hexdigest()


def file_record(path: Path) -> dict[str, Any]:
    return {"sha256": sha256_file(path), "size": path.stat().st_size}


def verify_entry(entry: dict[str, Any], root: Path = REPO) -> tuple[bool, str]:
    """Check one entry's file exists and matches its size and SHA-256."""
    path = root / entry["path"]
    if not path.is_file():
        return False, f"missing: {entry['path']}"
    size = path.stat().st_size
    if size != entry["size"]:
        return False, f"size {size} != manifest {entry['size']}: {entry['path']}"
    digest = sha256_file(path)
    if digest != entry["sha256"]:
        return False, f"sha256 {digest} != manifest {entry['sha256']}: {entry['path']}"
    return True, f"ok: {entry['path']}"


def verify(entries: list[dict[str, Any]], root: Path = REPO, out=sys.stdout) -> int:
    """Verify every entry; return the number of failures."""
    failures = 0
    for entry in entries:
        ok, msg = verify_entry(entry, root)
        failures += not ok
        print(f"{'OK  ' if ok else 'FAIL'} {entry['name']}: {msg}", file=out)
    return failures


# ----------------------------------------------------------------- downloads


def _session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    return s


def request_with_retry(
    session: requests.Session,
    url: str,
    params: dict[str, Any] | None = None,
    *,
    attempts: int = 5,
    backoff: float = 2.0,
    timeout: float = 300,
    stream: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    redact: str | None = None,
) -> requests.Response:
    """GET with exponential backoff on connection errors, 429 and 5xx.

    ``redact`` is removed from any error message (used for the API key).
    """
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            resp = session.get(url, params=params, timeout=timeout, stream=stream)
            if resp.status_code == 429 or resp.status_code >= 500:
                raise requests.HTTPError(f"HTTP {resp.status_code}")
            resp.raise_for_status()
            return resp
        except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as exc:
            last = exc
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status is not None and 400 <= status < 500 and status != 429:
                break  # client errors don't get better with retries
            if attempt < attempts - 1:
                sleep(backoff * 2**attempt)
    msg = str(last)
    if redact:
        msg = msg.replace(redact, "***")
    raise RuntimeError(f"GET failed after retries: {msg}") from None


def download_to(
    session: requests.Session,
    url: str,
    dest: Path,
    params: dict[str, Any] | None = None,
    redact: str | None = None,
) -> None:
    """Stream ``url`` into ``dest`` (via a temporary file in the same folder)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    resp = request_with_retry(session, url, params=params, stream=True, redact=redact)
    with open(tmp, "wb") as fh:
        for block in resp.iter_content(1 << 20):
            fh.write(block)
    tmp.replace(dest)


def manual_instructions(entry: dict[str, Any]) -> str:
    """How to get a ``kind = "manual"`` entry by hand (its host refuses automated clients)."""
    return (
        f"FAIL {entry['name']}: missing, and it must be downloaded by hand in a browser "
        f"(the host refuses automated clients).\n"
        f"     1. Open {entry.get('page') or entry.get('url')} and read the terms of use.\n"
        f"     2. Download {entry.get('url')}\n"
        f"     3. Save it as {entry['path']} (a new, empty folder).\n"
        f"     4. Run `fetch_inputs.py verify`: size {entry['size']}, sha256 {entry['sha256']}."
    )


def census_api_key() -> str:
    """Read CENSUS_API_KEY from the environment or ``.env`` (never printed)."""
    key = os.environ.get("CENSUS_API_KEY")
    if not key:
        env = REPO / ".env"
        if env.exists():
            for line in env.read_text().splitlines():
                name, _, value = line.partition("=")
                if name.strip() == "CENSUS_API_KEY":
                    key = value.strip().strip("'\"")
    if not key:
        raise ManifestError("CENSUS_API_KEY is not set (environment or .env)")
    return key


def fetch(
    entries: list[dict[str, Any]],
    names: list[str] | None = None,
    root: Path = REPO,
    session: requests.Session | None = None,
) -> int:
    """Download entries whose file is missing, then verify them.

    Returns the number of entries that are still missing or don't verify.
    """
    session = session or _session()
    selected = [e for e in entries if not names or e["name"] in names]
    unknown = set(names or []) - {e["name"] for e in entries}
    if unknown:
        raise ManifestError(f"no manifest entry named {sorted(unknown)}")
    failures = 0
    for entry in selected:
        path = root / entry["path"]
        if not path.is_file():
            kind = entry.get("kind", "http")
            if kind == "manual":
                print(manual_instructions(entry))
                failures += 1
                continue
            if not entry["refetchable"] or not entry.get("url"):
                print(f"FAIL {entry['name']}: missing and not refetchable: {entry['path']}")
                failures += 1
                continue
            print(f"GET  {entry['name']}: {entry['url']}")
            if kind == "census_api":
                key = census_api_key()
                download_to(session, entry["url"], path, params={"key": key}, redact=key)
            elif kind == "http":
                download_to(session, entry["url"], path)
            else:
                print(f"FAIL {entry['name']}: kind {kind!r} cannot be fetched")
                failures += 1
                continue
        ok, msg = verify_entry(entry, root)
        failures += not ok
        print(f"{'OK  ' if ok else 'FAIL'} {entry['name']}: {msg}")
    return failures


def sync_metadata(entries: list[dict[str, Any]], path: Path = METADATA_PATH) -> None:
    """Record every manifest entry (version, URL, SHA-256) in the metadata file.

    Keeps other keys already in ``data_source_metadata.json`` (for example the
    conserved-lands record written by ``conserved-lands``).
    """
    meta = json.loads(path.read_text()) if path.exists() else {}
    meta["manifest"] = {
        e["name"]: {
            k: e[k]
            for k in ("path", "url", "sha256", "size", "retrieved", "refetchable", "notes")
            if k in e
        }
        for e in entries
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(meta, indent=2) + "\n")


# ----------------------------------------------------------- ArcGIS paging


@dataclass
class LayerSnapshot:
    features: list[dict[str, Any]]
    crs: str | None
    count: int
    info: dict[str, Any]
    pages: list[bytes]
    page_size: int


def arcgis_json(
    session: requests.Session,
    url: str,
    params: dict[str, Any],
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[dict[str, Any], bytes]:
    """GET an ArcGIS REST endpoint; raise on an ``error`` payload."""
    resp = request_with_retry(session, url, params=params, sleep=sleep)
    body = resp.content
    data = json.loads(body)
    if isinstance(data, dict) and "error" in data:
        raise RuntimeError(f"ArcGIS error from {url}: {data['error']}")
    return data, body


def arcgis_count(session: requests.Session, layer_url: str, where: str = "1=1", **kw) -> int:
    data, _ = arcgis_json(
        session,
        f"{layer_url}/query",
        {"where": where, "returnCountOnly": "true", "f": "json"},
        **kw,
    )
    return int(data["count"])


def iter_arcgis_pages(
    session: requests.Session,
    layer_url: str,
    page_size: int,
    *,
    out_sr: int = CONSERVED_LANDS_SR,
    order_by: str = "OBJECTID",
    where: str = "1=1",
    max_pages: int = 10_000,
    sleep: Callable[[float], None] = time.sleep,
) -> Iterator[tuple[dict[str, Any], bytes]]:
    """Yield GeoJSON pages from ``layer_url/query`` using resultOffset paging.

    Stops after an empty page, or a short page that does not report
    ``exceededTransferLimit``.
    """
    for page in range(max_pages):
        params = {
            "where": where,
            "outFields": "*",
            "orderByFields": order_by,
            "resultOffset": page * page_size,
            "resultRecordCount": page_size,
            "outSR": out_sr,
            "returnGeometry": "true",
            "f": "geojson",
        }
        data, body = arcgis_json(session, f"{layer_url}/query", params, sleep=sleep)
        features = data.get("features", [])
        if not features:
            return
        yield data, body
        exceeded = bool((data.get("properties") or {}).get("exceededTransferLimit"))
        if len(features) < page_size and not exceeded:
            return
    raise RuntimeError(f"more than {max_pages} pages from {layer_url}")


def download_layer(
    session: requests.Session,
    layer_url: str,
    page_size: int | None = None,
    sleep: Callable[[float], None] = time.sleep,
    *,
    where: str = "1=1",
    out_sr: int = CONSERVED_LANDS_SR,
) -> LayerSnapshot:
    """Page through a FeatureServer layer and check the result is complete.

    ``where`` restricts the download (e.g. to one state) and the count check
    to the same rows; ``out_sr`` is the output CRS.

    Raises :class:`CountMismatchError` if the number of features differs from
    a live ``returnCountOnly`` query, if object IDs repeat, or if the layer's
    ``dataLastEditDate`` changes during the download.
    """
    info, _ = arcgis_json(session, layer_url, {"f": "json"}, sleep=sleep)
    max_records = int(info.get("maxRecordCount") or 1000)
    page_size = min(page_size or max_records, max_records)
    oid = info.get("objectIdField", "OBJECTID")
    count = arcgis_count(session, layer_url, where=where, sleep=sleep)

    features: list[dict[str, Any]] = []
    pages: list[bytes] = []
    crs = None
    pager = iter_arcgis_pages(
        session, layer_url, page_size, out_sr=out_sr, order_by=oid, where=where, sleep=sleep
    )
    for data, body in pager:
        features.extend(data["features"])
        pages.append(body)
        crs = crs or ((data.get("crs") or {}).get("properties") or {}).get("name")

    info_after, _ = arcgis_json(session, layer_url, {"f": "json"}, sleep=sleep)
    before = (info.get("editingInfo") or {}).get("dataLastEditDate")
    after = (info_after.get("editingInfo") or {}).get("dataLastEditDate")
    if before != after:
        raise CountMismatchError(f"layer edited during download ({before} -> {after})")

    if len(features) != count:
        raise CountMismatchError(f"downloaded {len(features)} features, service reports {count}")
    ids = [f.get("properties", {}).get(oid, f.get("id")) for f in features]
    if len(set(ids)) != len(ids):
        raise CountMismatchError(f"{len(ids) - len(set(ids))} repeated {oid} values")
    return LayerSnapshot(
        features=features, crs=crs, count=count, info=info, pages=pages, page_size=page_size
    )


def _epoch_ms_to_iso(ms: int | None) -> str | None:
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat().replace("+00:00", "Z")


def snapshot_conserved_lands(
    layer_url: str = CONSERVED_LANDS_LAYER,
    root: Path = REPO,
    day: str | None = None,
) -> dict[str, Any]:
    """Download the conserved-lands layer to GeoParquet and record it."""
    import geopandas as gpd

    day = day or date.today().isoformat()
    out_dir = root / "data" / "raw" / "conserved_lands" / day
    if out_dir.exists() and any(out_dir.iterdir()):
        raise ManifestError(f"{out_dir} already exists and is not empty")
    out_dir.mkdir(parents=True, exist_ok=True)

    snap = download_layer(_session(), layer_url)
    pages_dir = out_dir / "pages"
    pages_dir.mkdir()
    for i, body in enumerate(snap.pages):
        (pages_dir / f"page_{i:04d}.geojson").write_bytes(body)

    crs = snap.crs or f"EPSG:{CONSERVED_LANDS_SR}"
    gdf = gpd.GeoDataFrame.from_features(snap.features, crs=crs)
    if gdf.crs.to_epsg() != CONSERVED_LANDS_SR:
        raise ManifestError(f"unexpected CRS {gdf.crs} (wanted EPSG:{CONSERVED_LANDS_SR})")
    gdf = gdf.sort_values("OBJECTID", kind="mergesort").reset_index(drop=True)
    out = out_dir / "Maine_Conserved_Lands_All.parquet"
    gdf.to_parquet(out, index=False)

    editing = snap.info.get("editingInfo") or {}
    last_edit = _epoch_ms_to_iso(editing.get("dataLastEditDate"))
    rec = file_record(out)
    entry = {
        "name": CONSERVED_LANDS_NAME,
        "path": str(out.relative_to(root)),
        "url": layer_url,
        **rec,
        "retrieved": day,
        "licence": "Maine GeoLibrary / Maine DACF public data; no licence stated on the "
        "FeatureServer (see the ArcGIS Hub item 'Maine Conserved Lands')",
        "refetchable": False,
        "kind": "snapshot",
        "notes": f"Live FeatureServer layer paged with resultOffset/resultRecordCount="
        f"{snap.page_size}, orderByFields=OBJECTID, "
        f"outSR={CONSERVED_LANDS_SR}, f=geojson; written as GeoParquet by "
        "`fetch_inputs.py conserved-lands`. The layer changes in place, so this snapshot "
        "cannot be fetched again. Raw GeoJSON pages are kept in pages/ next to it.",
        "record_count": len(snap.features),
        "live_count": snap.count,
        "data_last_edit_date": last_edit or "",
        "crs": f"EPSG:{CONSERVED_LANDS_SR}",
    }
    upsert_entry(entry, root / "data" / "manifest.toml")

    meta_path = root / "data" / "data_source_metadata.json"
    meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    meta["Maine Conserved Lands (FeatureServer)"] = {
        "url": layer_url,
        "local_path": entry["path"],
        "retrieved": day,
        "dataLastEditDate": last_edit,
        "dataLastEditDate_ms": editing.get("dataLastEditDate"),
        "record_count": len(snap.features),
        "live_count": snap.count,
        "sha256": rec["sha256"],
        "size": rec["size"],
    }
    meta_path.write_text(json.dumps(meta, indent=2) + "\n")
    return entry


# ------------------------------------------------------------------- census


def snapshot_census_pl(root: Path = REPO, day: str | None = None, state: str = "23") -> dict:
    """Pull 2020 PL 94-171 block counts (incl. P3_001N, 18+) for one state."""
    day = day or date.today().isoformat()
    out = root / "data" / "raw" / "census" / day / f"pl2020_st{state}_blocks.json"
    if out.exists():
        raise ManifestError(f"{out} already exists")
    url = (
        f"{CENSUS_PL_URL}?get={','.join(CENSUS_PL_FIELDS)}&for=block:*&in=state:{state}%20county:*"
    )
    key = census_api_key()
    download_to(_session(), url, out, params={"key": key}, redact=key)
    rows = json.loads(out.read_bytes())
    if rows[0][: len(CENSUS_PL_FIELDS)] != CENSUS_PL_FIELDS:
        raise ManifestError(f"unexpected header {rows[0]}")
    entry = {
        "name": CENSUS_PL_NAME,
        "path": str(out.relative_to(root)),
        "url": url,
        **file_record(out),
        "retrieved": day,
        "licence": "Public domain (US Census Bureau)",
        "refetchable": True,
        "kind": "census_api",
        "notes": "2020 Census P.L. 94-171 Redistricting Data, all Maine blocks: P1_001N total, "
        "P1_003N white alone, P2_001N/P2_002N total/Hispanic, P3_001N total 18 and over. "
        "Under-18 = P1_001N - P3_001N. The API key is added at fetch time and not stored. "
        "The API reformatting its JSON would change the hash; the values would not change.",
        "record_count": len(rows) - 1,
    }
    upsert_entry(entry, root / "data" / "manifest.toml")
    return entry


# ----------------------------------------------------- TIGER reference layers

TIGER2020_BASE = "https://www2.census.gov/geo/tiger/TIGER2020"
TIGER_LICENCE = "Public domain (US Census Bureau TIGER/Line)"
# Maine's 16 counties (FIPS 23001-23031, odd codes).
MAINE_COUNTY_FIPS = tuple(f"{c:03d}" for c in range(1, 32, 2))


@dataclass(frozen=True)
class TigerSpec:
    """One TIGER/Line 2020 file used as a map reference layer (refresh S7c)."""

    name: str
    url: str
    subdir: str  # under data/raw/, before the date folder
    notes: str


def tiger_reference_specs(state: str = "23", coastline: bool = False) -> list[TigerSpec]:
    """County subdivisions, per-county area water and (optionally) the coastline.

    Each file gets its own new folder. Roads (``PRISECROADS``) would be one more
    spec here; they are not fetched yet.
    """
    specs = [
        TigerSpec(
            name="tiger2020_cousub",
            url=f"{TIGER2020_BASE}/COUSUB/tl_2020_{state}_cousub.zip",
            subdir="tiger2020_cousub",
            notes="TIGER/Line 2020 county subdivisions for Maine (towns, cities, plantations, "
            "townships and unorganized territories). Same vintage as the blocks. Used for the "
            "town outlines on the maps and to frame the city insets (refresh S7c).",
        )
    ]
    for county in MAINE_COUNTY_FIPS:
        specs.append(
            TigerSpec(
                name=f"tiger2020_areawater_{state}{county}",
                url=f"{TIGER2020_BASE}/AREAWATER/tl_2020_{state}{county}_areawater.zip",
                subdir=f"tiger2020_areawater/{state}{county}",
                notes=f"TIGER/Line 2020 area hydrography for county {state}{county}. Used to "
                "clip blocks to land before the hex crosswalk and to draw water on the maps "
                "(refresh S7c).",
            )
        )
    if coastline:
        specs.append(
            TigerSpec(
                name="tiger2020_coastline",
                url=f"{TIGER2020_BASE}/COASTLINE/tl_2020_us_coastline.zip",
                subdir="tiger2020_coastline",
                notes="TIGER/Line 2020 national coastline.",
            )
        )
    return specs


def snapshot_tiger_reference(
    root: Path = REPO,
    day: str | None = None,
    coastline: bool = False,
    session: requests.Session | None = None,
) -> list[dict[str, Any]]:
    """Download the TIGER reference layers, each into its own new folder, and pin them.

    Entries already in the manifest whose file verifies are left alone. A
    folder that exists for an unpinned file is an error (no overwriting).
    """
    day = day or date.today().isoformat()
    manifest = root / "data" / "manifest.toml"
    pinned = {e["name"]: e for e in load_manifest(manifest)} if manifest.exists() else {}
    session = session or _session()
    out = []
    for spec in tiger_reference_specs(coastline=coastline):
        if spec.name in pinned and verify_entry(pinned[spec.name], root)[0]:
            out.append(pinned[spec.name])
            continue
        folder = root / "data" / "raw" / spec.subdir / day
        if folder.exists() and any(folder.iterdir()):
            raise ManifestError(f"{folder} already exists and is not empty")
        dest = folder / spec.url.rsplit("/", 1)[1]
        print(f"GET  {spec.name}: {spec.url}")
        download_to(session, spec.url, dest)
        entry = {
            "name": spec.name,
            "path": str(dest.relative_to(root)),
            "url": spec.url,
            **file_record(dest),
            "retrieved": day,
            "licence": TIGER_LICENCE,
            "refetchable": True,
            "kind": "http",
            "notes": spec.notes,
        }
        upsert_entry(entry, manifest)
        out.append(entry)
    return out


# ------------------------------------------------------ park sources (S7e)

ZENODO_NEPOS = "https://zenodo.org/api/records/7764284/files"
NEPOS_LICENCE = "CC-BY-4.0 (Zenodo record 7764284, Harvard Forest / Highstead)"
PADUS41_LAYER = "https://edits.nationalmap.gov/arcgis/rest/services/PAD-US/PAD_US_4_1/MapServer/0"
PADUS41_WHERE = "State_Nm='ME'"
PADUS_LICENCE = (
    "Public domain (US federal government work, USGS GAP); see the FGDC metadata's "
    "access and use constraints (padus41_metadata_fgdc)"
)
PADUS41_NAME = "padus41_maine_fee"
# TPL ParkServe (parkserve_2026_05) is kind = "manual": tpl.org returns HTTP 403
# (Cloudflare) to automated clients, so the zip was downloaded by hand; `fetch`
# prints instructions. Its Terms of Use PDF on parkserve.tpl.org is fetchable.
PARKSERVE_PAGE = "https://www.tpl.org/park-data-downloads"


@dataclass(frozen=True)
class ParkFileSpec:
    """One plain-HTTP file for the park-source comparison (refresh S7e)."""

    name: str
    url: str
    subdir: str  # under data/raw/, before the date folder
    filename: str
    licence: str
    notes: str


def park_source_specs() -> list[ParkFileSpec]:
    """NE POS v1.2 (geodatabase + metadata) and the PAD-US 4.1 FGDC metadata."""
    return [
        ParkFileSpec(
            name="nepos_v1_2_gdb",
            url=f"{ZENODO_NEPOS}/NE_POS_v1-2_GDB.zip/content",
            subdir="nepos_v1_2",
            filename="NE_POS_v1-2_GDB.zip",
            licence=NEPOS_LICENCE,
            notes="New England Protected Open Space v1.2 (Harvard Forest), file geodatabase; "
            "DOI 10.5281/zenodo.7764284, published 2023-03-23, data compiled May 2021 - "
            "March 2022. Zenodo md5 f12d079cb5ab07d508ee930bca60d657. Used only for the "
            "S7e park-source comparison.",
        ),
        ParkFileSpec(
            name="nepos_v1_2_metadata",
            url=f"{ZENODO_NEPOS}/POS%20Metadata%20v1-2.docx/content",
            subdir="nepos_v1_2_metadata",
            filename="POS_Metadata_v1-2.docx",
            licence=NEPOS_LICENCE,
            notes="NE POS v1.2 metadata (field definitions, including public access). "
            "Zenodo md5 d0477819f444d77c120746796dbd230c.",
        ),
        ParkFileSpec(
            name="parkserve_terms_2023",
            url="https://parkserve.tpl.org/downloads/ParkServe_Terms_of_Use_May_2023.pdf",
            subdir="parkserve_terms",
            filename="ParkServe_Terms_of_Use_May_2023.pdf",
            licence="(c) 2023 The Trust for Public Land; the terms document itself",
            notes="TPL 'Legal Disclosure & Terms of Use' (May 2023), linked from the useLimit "
            "of AllServiceAreas.shp.xml in the ParkServe 2026-05 download. Personal, "
            "non-commercial use; no modification, public display or redistribution without "
            "TPL's written consent; OSM content under ODbL. The live tpl.org terms page "
            "is blocked to automated clients and was not read.",
        ),
        ParkFileSpec(
            name="padus41_metadata_fgdc",
            url="https://www.sciencebase.gov/catalog/file/get/652d4fc5d34e44db0e2ee45e?f=__disk__"
            "d8%2F5c%2F20%2Fd85c206a2f30b1d3cc3c85c4e0ac0cfd06370497",
            subdir="padus41_metadata",
            filename="PADUS41_MetadataXML_FGDC.xml",
            licence="Public domain (US federal government work, USGS GAP)",
            notes="PAD-US 4.1 FGDC metadata from ScienceBase item 652d4fc5d34e44db0e2ee45e "
            "(PAD-US 4.1 Full Inventory Database, published 2025-03-31; DOI "
            "10.5066/P96WBCHS). Holds the access and use constraints.",
        ),
    ]


def snapshot_park_sources(
    root: Path = REPO,
    day: str | None = None,
    session: requests.Session | None = None,
) -> list[dict[str, Any]]:
    """Download and pin the S7e park-source candidates, each in its own new folder.

    NE POS v1.2 and the PAD-US metadata are plain files. PAD-US 4.1 itself is
    snapshotted from the USGS PAD-US 4.1 MapServer (Fee layer, Maine rows),
    because the ScienceBase state file is served only through a JavaScript
    file manager. Entries that already verify are left alone.
    """
    import geopandas as gpd

    day = day or date.today().isoformat()
    manifest = root / "data" / "manifest.toml"
    pinned = {e["name"]: e for e in load_manifest(manifest)} if manifest.exists() else {}
    session = session or _session()
    out: list[dict[str, Any]] = []

    def new_folder(subdir: str) -> Path:
        folder = root / "data" / "raw" / subdir / day
        if folder.exists() and any(folder.iterdir()):
            raise ManifestError(f"{folder} already exists and is not empty")
        return folder

    for spec in park_source_specs():
        if spec.name in pinned and verify_entry(pinned[spec.name], root)[0]:
            out.append(pinned[spec.name])
            continue
        dest = new_folder(spec.subdir) / spec.filename
        print(f"GET  {spec.name}: {spec.url}")
        download_to(session, spec.url, dest)
        entry = {
            "name": spec.name,
            "path": str(dest.relative_to(root)),
            "url": spec.url,
            **file_record(dest),
            "retrieved": day,
            "licence": spec.licence,
            "refetchable": True,
            "kind": "http",
            "notes": spec.notes,
        }
        upsert_entry(entry, manifest)
        out.append(entry)

    if PADUS41_NAME in pinned and verify_entry(pinned[PADUS41_NAME], root)[0]:
        out.append(pinned[PADUS41_NAME])
        return out
    folder = new_folder("padus41_maine")
    print(f"GET  {PADUS41_NAME}: {PADUS41_LAYER} where {PADUS41_WHERE}")
    snap = download_layer(session, PADUS41_LAYER, where=PADUS41_WHERE, out_sr=CONSERVED_LANDS_SR)
    pages_dir = folder / "pages"
    pages_dir.mkdir(parents=True)
    for i, body in enumerate(snap.pages):
        (pages_dir / f"page_{i:04d}.geojson").write_bytes(body)
    gdf = gpd.GeoDataFrame.from_features(snap.features, crs=snap.crs or "EPSG:26919")
    if gdf.crs.to_epsg() != CONSERVED_LANDS_SR:
        raise ManifestError(f"unexpected CRS {gdf.crs} (wanted EPSG:{CONSERVED_LANDS_SR})")
    gdf = gdf.sort_values("OBJECTID", kind="mergesort").reset_index(drop=True)
    dest = folder / "PADUS4_1_Fee_ME.parquet"
    gdf.to_parquet(dest, index=False)
    entry = {
        "name": PADUS41_NAME,
        "path": str(dest.relative_to(root)),
        "url": PADUS41_LAYER,
        **file_record(dest),
        "retrieved": day,
        "licence": PADUS_LICENCE,
        "refetchable": False,
        "kind": "snapshot",
        "notes": f"PAD-US 4.1 Fee layer (published 2025-03-31), rows where {PADUS41_WHERE}, "
        f"paged with resultOffset/resultRecordCount={snap.page_size}, orderByFields=OBJECTID, "
        f"outSR={CONSERVED_LANDS_SR}, f=geojson; written as GeoParquet by "
        "`fetch_inputs.py park-sources`. The service has only the Fee layer (no Easement, "
        "Designation or Proclamation). The ScienceBase Maine state file "
        "(PADUS4_1_State_ME_GDB_KMZ.zip, 238,154,663 bytes, item 6759abcfd34edfeb8710a004) "
        "is served only through ScienceBase's JavaScript file manager and was not fetched. "
        "Raw GeoJSON pages are kept in pages/ next to it.",
        "record_count": len(snap.features),
        "live_count": snap.count,
        "crs": f"EPSG:{CONSERVED_LANDS_SR}",
    }
    upsert_entry(entry, manifest)
    out.append(entry)
    return out


# ---------------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--manifest", type=Path, default=MANIFEST_PATH)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("verify", help="check every manifest entry")
    f = sub.add_parser("fetch", help="download missing refetchable entries and verify")
    f.add_argument("names", nargs="*")
    c = sub.add_parser("conserved-lands", help="new conserved-lands FeatureServer snapshot")
    c.add_argument("--date", help="snapshot folder date (default today)")
    p = sub.add_parser("census", help="new 2020 PL block pull (needs CENSUS_API_KEY)")
    p.add_argument("--date", help="snapshot folder date (default today)")
    t = sub.add_parser("tiger-reference", help="TIGER 2020 towns and area water for the maps")
    t.add_argument("--date", help="download folder date (default today)")
    t.add_argument("--coastline", action="store_true", help="also fetch the national coastline")
    k = sub.add_parser("park-sources", help="NE POS v1.2 and PAD-US 4.1 (Maine) for S7e")
    k.add_argument("--date", help="download folder date (default today)")
    args = parser.parse_args(argv)

    if args.cmd == "verify":
        failures = verify(load_manifest(args.manifest))
        print(f"{failures} failure(s)")
        return 1 if failures else 0
    if args.cmd == "fetch":
        entries = load_manifest(args.manifest)
        failures = fetch(entries, args.names or None)
        if not failures:
            sync_metadata(entries)
        print(f"{failures} failure(s)")
        return 1 if failures else 0
    if args.cmd == "conserved-lands":
        entry = snapshot_conserved_lands(day=args.date)
        print(
            f"{entry['record_count']} features (live count {entry['live_count']}), "
            f"dataLastEditDate {entry['data_last_edit_date']}, sha256 {entry['sha256']}"
        )
        return 0
    if args.cmd == "census":
        entry = snapshot_census_pl(day=args.date)
        print(f"{entry['record_count']} blocks, sha256 {entry['sha256']}")
        return 0
    if args.cmd == "tiger-reference":
        for e in snapshot_tiger_reference(day=args.date, coastline=args.coastline):
            print(f"OK   {e['name']}: {e['size']} bytes, sha256 {e['sha256']}")
        return 0
    if args.cmd == "park-sources":
        for e in snapshot_park_sources(day=args.date):
            print(f"OK   {e['name']}: {e['size']} bytes, sha256 {e['sha256']}")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
