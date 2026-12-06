#!/usr/bin/env python3
"""
Update data sources when new versions become available.
This script downloads and updates data files based on probe_data_sources.py metadata.

Conserved lands and CEJST are retired here (S3): they are pinned in
``data/manifest.toml`` and downloaded and verified by ``src/fetch_inputs.py``.
"""

import logging
import shutil
import sys
import zipfile
from datetime import datetime
from pathlib import Path

import osmnx as ox
import requests

# Import from probe_data_sources
from probe_data_sources import DATA_SOURCES, load_metadata, save_metadata

# Set up logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[logging.FileHandler("data/update_log.txt"), logging.StreamHandler()],
)

# Set OSMnx cache folder
ox.settings.cache_folder = "./cache/"


def download_file(url: str, output_path: Path, chunk_size: int = 8192) -> bool:
    """Download a file from URL to output path."""
    try:
        logging.info(f"Downloading {url} to {output_path}")
        output_path.parent.mkdir(parents=True, exist_ok=True)

        response = requests.get(url, stream=True, timeout=300)
        response.raise_for_status()

        total_size = int(response.headers.get("Content-Length", 0))
        downloaded = 0

        with open(output_path, "wb") as f:
            for chunk in response.iter_content(chunk_size=chunk_size):
                if chunk:
                    f.write(chunk)
                    downloaded += len(chunk)
                    if total_size > 0:
                        percent = (downloaded / total_size) * 100
                        if downloaded % (chunk_size * 100) == 0:  # Log every 100 chunks
                            logging.info(
                                f"Downloaded {percent:.1f}% ({downloaded}/{total_size} bytes)"
                            )

        logging.info(f"Successfully downloaded {output_path}")
        return True
    except Exception as e:
        logging.error(f"Error downloading {url}: {e}")
        return False


def extract_zip(zip_path: Path, extract_to: Path) -> bool:
    """Extract a zip file to a directory."""
    try:
        logging.info(f"Extracting {zip_path} to {extract_to}")
        extract_to.mkdir(parents=True, exist_ok=True)

        with zipfile.ZipFile(zip_path, "r") as zip_ref:
            zip_ref.extractall(extract_to)

        logging.info(f"Successfully extracted to {extract_to}")
        return True
    except Exception as e:
        logging.error(f"Error extracting {zip_path}: {e}")
        return False


def update_census_tiger_line(name: str, config: dict) -> bool:
    """Update Census TIGER/Line data."""
    url = config["url"]
    local_path = config.get("local_path")

    if not local_path:
        # Determine local path from URL
        filename = url.split("/")[-1]
        local_path = f"data/{filename}"

    local_file = Path(local_path)

    # Check if update is needed
    metadata = load_metadata()
    source_metadata = metadata.get(name, {})

    if not source_metadata.get("update_available", False):
        logging.info(f"{name}: No update available")
        return True

    # Download the file
    temp_file = local_file.with_suffix(".tmp")
    if download_file(url, temp_file):
        # Backup old file if it exists
        if local_file.exists():
            backup_file = local_file.with_suffix(".bak")
            shutil.move(local_file, backup_file)
            logging.info(f"Backed up old file to {backup_file}")

        # Move temp file to final location
        shutil.move(temp_file, local_file)

        # Extract if it's a zip file
        if local_file.suffix == ".zip":
            extract_dir = local_file.parent / local_file.stem
            if extract_zip(local_file, extract_dir):
                logging.info(f"{name}: Successfully updated")
                # Update metadata
                source_metadata["local_date"] = datetime.now().isoformat()
                source_metadata["update_available"] = False
                source_metadata["last_updated"] = datetime.now().isoformat()
                metadata[name] = source_metadata
                save_metadata(metadata)
                return True

        return True
    else:
        return False


def update_arcgis_service(name: str, config: dict) -> bool:  # noqa: ARG001
    """Retired (S3): the conserved-lands download moved to ``fetch_inputs.py``.

    The old code requested ``resultRecordCount=None`` from a dead MapServer and
    would have kept only the first page (2,000 of 12,851 records). The
    replacement pages through the FeatureServer, checks the count against
    ``returnCountOnly``, writes GeoParquet and records the snapshot in
    ``data/manifest.toml``::

        uv run python -I src/fetch_inputs.py conserved-lands
    """
    logging.error(
        f"{name}: retired. Run `uv run python -I src/fetch_inputs.py conserved-lands` instead."
    )
    return False


def update_osmnx_graphs(name: str, config: dict) -> bool:
    """Update OSMnx street network graphs."""
    params = config.get("params", {})
    place = params.get("place", {})
    network_type = params.get("network_type", "walk")

    try:
        logging.info(f"Downloading OSMnx graph for {place} ({network_type} network)...")

        # Download graph
        G = ox.graph_from_place(place, network_type=network_type, simplify=True)

        if G is None or len(G.nodes) == 0:
            logging.error(f"{name}: Failed to download graph")
            return False

        # Save graph
        state_name = place.get("state", "unknown").lower().replace(" ", "_")
        output_file = Path(f"data/graphs/{state_name}_{network_type}.graphml")
        output_file.parent.mkdir(parents=True, exist_ok=True)

        ox.save_graphml(G, str(output_file))

        logging.info(f"{name}: Successfully downloaded graph with {len(G.nodes)} nodes")

        # Update metadata
        metadata = load_metadata()
        source_metadata = metadata.get(name, {})
        source_metadata["local_date"] = datetime.now().isoformat()
        source_metadata["update_available"] = False
        source_metadata["last_updated"] = datetime.now().isoformat()
        source_metadata["node_count"] = len(G.nodes)
        metadata[name] = source_metadata
        save_metadata(metadata)

        return True

    except Exception as e:
        logging.error(f"Error updating {name}: {e}")
        return False


def update_cejst(name: str, config: dict) -> bool:  # noqa: ARG001
    """Retired (S3): CEJST is pinned in ``data/manifest.toml`` and fetched there.

    The old code wrote ``data/cejst-us.zip``, which the pipeline never read.
    Each equity source now has one path (its manifest entry), used by both the
    fetcher and ``run_pipeline.py --equity-source``::

        uv run python -I src/fetch_inputs.py fetch cejst2_usa
    """
    logging.error(
        f"{name}: retired. Run `uv run python -I src/fetch_inputs.py fetch cejst2_usa` instead."
    )
    return False


def update_data_source(name: str, config: dict) -> bool:
    """Update a single data source based on its type."""
    source_type = config["type"]

    logging.info(f"Updating {name} ({source_type})...")

    if source_type == "http":
        # Check if this is CEJST data source
        if "CEJST" in name:
            return update_cejst(name, config)
        else:
            return update_census_tiger_line(name, config)
    elif source_type == "arcgis":
        return update_arcgis_service(name, config)
    elif source_type == "osmnx":
        return update_osmnx_graphs(name, config)
    else:
        logging.warning(f"{name}: Update not implemented for type {source_type}")
        return False


def update_all_sources(force: bool = False) -> dict[str, bool]:
    """Update all data sources that have updates available."""
    metadata = load_metadata()
    results = {}

    for name, config in DATA_SOURCES.items():
        source_metadata = metadata.get(name, {})

        if force or source_metadata.get("update_available", False):
            if not isinstance(config, dict):
                raise TypeError(f"Config for {name} must be a dict, got {type(config)}")
            success = update_data_source(name, config)
            results[name] = success
        else:
            logging.info(f"{name}: No update needed")
            results[name] = True  # Not an error, just no update needed

    return results


def main():
    """Main function."""
    import argparse

    parser = argparse.ArgumentParser(description="Update data sources")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force update all sources, even if no update is available",
    )
    parser.add_argument("--source", type=str, help="Update a specific source by name")

    args = parser.parse_args()

    print("=" * 70)
    print("Access Project - Data Source Update")
    print("=" * 70)

    if args.source:
        # Update single source
        if args.source in DATA_SOURCES:
            config = DATA_SOURCES[args.source]
            if not isinstance(config, dict):
                raise TypeError(f"Config for {args.source} must be a dict, got {type(config)}")
            success = update_data_source(args.source, config)
            sys.exit(0 if success else 1)
        else:
            print(f"Error: Source '{args.source}' not found")
            print(f"Available sources: {', '.join(DATA_SOURCES.keys())}")
            sys.exit(1)
    else:
        # Update all sources
        results = update_all_sources(force=args.force)

        print("\n" + "=" * 70)
        print("UPDATE SUMMARY")
        print("=" * 70)

        success_count = sum(1 for v in results.values() if v)
        total_count = len(results)

        for name, success in results.items():
            status = "✓ SUCCESS" if success else "✗ FAILED"
            print(f"{status}: {name}")

        print(f"\nUpdated {success_count}/{total_count} sources successfully")

        if success_count == total_count:
            return 0
        else:
            return 1


if __name__ == "__main__":
    sys.exit(main())
