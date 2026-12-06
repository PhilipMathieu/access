#!/usr/bin/env python3
"""
Run the complete analysis pipeline with updated data.

This script runs all processing steps:
1. Process updated data (add centroids/node IDs if needed)
2. Calculate walk times for blocks
3. Merge walk times with blocks
4. Create ejblocks with census/CEJST data
5. Generate visualizations
6. Generate H3 relationship files
"""

import logging
import os
import sys
from pathlib import Path

# Add parent directory to path to import h3 module
sys.path.insert(0, str(Path(__file__).parent.parent))

from dotenv import load_dotenv

from config.defaults import DEFAULT_H3_RESOLUTION_AREA, DEFAULT_TRAVEL_SPEED, DEFAULT_TRIP_TIMES
from config.inputs import (
    CENSUS_PL_INPUT,
    EQUITY_SOURCES,
    RELATIONSHIP_INPUT,
    equity_path,
    equity_source,
    input_path,
)
from config.regions import get_region_config
from exceptions import DataError, ProcessingError, ValidationError
from h3_utils.relationship import generate_h3_relationship_area
from merging.analysis import create_ejblocks
from merging.blocks import dissolve_blocks, merge_walk_times
from utils.validation import (
    validate_blocks_data,
    validate_file_exists,
    validate_output_file,
    validate_walk_times_data,
)
from visualization.figures import generate_all_figures
from walk_times.calculate import process_walk_times

# Set up logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[logging.FileHandler("data/pipeline_log.txt"), logging.StreamHandler()],
)
logger = logging.getLogger(__name__)

# Load environment variables
load_dotenv()


def check_required_files(region_config, equity_source_key: str = "cejst1") -> bool:
    """Check that all required input files exist."""
    logger.info("Checking required files...")

    required_files = [
        ("Graph", Path("data/graphs/maine_walk.graphml")),
        ("Blocks", region_config.get_blocks_path(with_nodes=True)),
        ("Conserved Lands", Path("data/conserved_lands/Maine_Conserved_Lands_with_nodes.shp.zip")),
        (f"Equity source ({equity_source_key})", equity_path(equity_source_key)),
        ("Relationship File", input_path(RELATIONSHIP_INPUT)),
    ]

    missing_files = []
    for name, path in required_files:
        if not path.exists():
            missing_files.append(f"{name}: {path}")
            logger.error(f"Missing required file: {name} at {path}")
        else:
            logger.info(f"✓ Found {name}: {path}")

    if missing_files:
        logger.error(f"Missing {len(missing_files)} required file(s)")
        return False

    return True


def run_pipeline(
    state: str = "Maine",
    census_api_key: str | None = None,
    skip_walk_times: bool = False,
    skip_merging: bool = False,
    skip_analysis: bool = False,
    skip_visualization: bool = False,
    skip_h3: bool = False,
    n_jobs: int = -1,
    results_version: str | None = None,
    equity_flag: str | None = None,
    assignment: str = "ceil_weighted",
    equity_source_key: str = "cejst1",
) -> bool:
    """Run the complete analysis pipeline.

    Args:
        state: State name (default: "Maine")
        census_api_key: Census API key (if None, reads from CENSUS_API_KEY env var)
        skip_walk_times: Skip walk time calculation step
        skip_merging: Skip merging step
        skip_analysis: Skip analysis step
        skip_visualization: Skip visualization step
        skip_h3: Skip H3 processing step
        n_jobs: Number of parallel workers for walk times (-1 = all CPUs, 1 = serial)
        results_version: If set, the analysis step writes results/<version>/results.json
        equity_flag: Tract disadvantaged flag; None means the source's default
            ("TC" for cejst1, "SN_C" for cejst2, "RPL_EJI" for eji2024)
        assignment: Tract-to-block rule for 2010-tract sources, "ceil_weighted" (v1)
            or "largest_overlap"
        equity_source_key: "cejst1" (v1), "cejst2" or "eji2024"; paths come from
            data/manifest.toml via config.inputs

    Returns:
        True if pipeline completed successfully, False otherwise
    """
    logger.info("=" * 70)
    logger.info("Access Project - Full Pipeline")
    logger.info("=" * 70)

    # Get region configuration
    region_config = get_region_config(state)
    if not region_config:
        logger.error(f"Could not find configuration for state: {state}")
        return False

    # Fix data_root to use absolute path from project root
    project_root = Path(__file__).parent.parent
    region_config.data_root = project_root / "data"

    logger.info(f"Processing state: {region_config.state_name} (FIPS: {region_config.state_fips})")

    # Equity source, flag and pinned input paths (from data/manifest.toml)
    source = equity_source(equity_source_key)
    equity_flag = equity_flag or source.default_flag
    if equity_flag not in source.flags:
        logger.error(f"--equity-flag {equity_flag} is not valid for {equity_source_key}")
        return False
    cejst_path = equity_path(equity_source_key)
    relationship_path = input_path(RELATIONSHIP_INPUT)
    pinned_census = input_path(CENSUS_PL_INPUT)
    census_path: Path | None = pinned_census if pinned_census.exists() else None

    # Check required files
    if not check_required_files(region_config, equity_source_key):
        return False

    # Get Census API key
    if census_api_key is None:
        census_api_key = os.getenv("CENSUS_API_KEY")

    if not census_api_key and census_path is None and not skip_analysis:
        logger.error("CENSUS_API_KEY not found. Set it in .env file or pass as argument.")
        logger.error("Skipping analysis step. Set skip_analysis=True to skip this check.")
        return False

    # Create output directories
    Path("data/walk_times").mkdir(parents=True, exist_ok=True)
    Path("data/joins").mkdir(parents=True, exist_ok=True)
    Path("figs").mkdir(parents=True, exist_ok=True)

    success = True

    # Step 1: Calculate walk times
    if not skip_walk_times:
        logger.info("\n" + "=" * 70)
        logger.info("STEP 1: Calculate Walk Times")
        logger.info("=" * 70)

        try:
            walk_times_output = Path("data/walk_times/walk_times_block_df.parquet")

            # Validation checkpoint: Validate input files
            logger.info("Validating input files for walk time calculation...")
            validate_file_exists(Path("data/graphs/maine_walk.graphml"), "Graph file")
            validate_file_exists(
                region_config.get_blocks_path(with_nodes=True), "Blocks file with nodes"
            )
            validate_file_exists(
                Path("data/conserved_lands/Maine_Conserved_Lands_with_nodes.shp.zip"),
                "Conserved lands file",
            )

            process_walk_times(
                geography_type="blocks",
                graph_path="data/graphs/maine_walk.graphml",
                geography_path=region_config.get_blocks_path(with_nodes=True),
                conserved_lands_path="data/conserved_lands/Maine_Conserved_Lands_with_nodes.shp.zip",
                output_path=walk_times_output,
                trip_times=DEFAULT_TRIP_TIMES,
                travel_speed=DEFAULT_TRAVEL_SPEED,
                region_config=region_config,
                n_jobs=n_jobs,
            )

            # Validation checkpoint: Validate output
            logger.info("Validating walk times output...")
            validate_output_file(walk_times_output)
            import pandas as pd

            walk_times_df = pd.read_parquet(walk_times_output)
            validate_walk_times_data(walk_times_df)

            logger.info(f"✓ Walk times calculated: {walk_times_output}")
        except (DataError, ValidationError, ProcessingError) as e:
            logger.error(f"✗ Error calculating walk times: {e}")
            success = False
        except Exception as e:
            logger.error(f"✗ Unexpected error calculating walk times: {e}", exc_info=True)
            success = False
    else:
        logger.info("Skipping walk time calculation")

    # Step 2: Merge walk times with blocks
    if not skip_merging and success:
        logger.info("\n" + "=" * 70)
        logger.info("STEP 2: Merge Walk Times with Blocks")
        logger.info("=" * 70)

        try:
            walk_times_path = Path("data/walk_times/walk_times_block_df.parquet")
            merge_output = Path("data/joins/block_merge.parquet")

            merge = merge_walk_times(
                blocks_path=region_config.get_blocks_path(with_nodes=True),
                walk_times_path=walk_times_path,
                conserved_lands_path="data/conserved_lands/Maine_Conserved_Lands_with_nodes.shp.zip",
                output_path=merge_output,
                trip_times=DEFAULT_TRIP_TIMES,
                region_config=region_config,
            )
            logger.info(f"✓ Merged walk times: {merge_output}")

            # Dissolve blocks
            dissolve_output = Path("data/joins/block_dissolve.parquet")
            dissolved = dissolve_blocks(merge, groupby_col="GEOID20")
            if str(dissolve_output).endswith(".parquet"):
                dissolved.to_parquet(str(dissolve_output))
            else:
                dissolved.to_file(str(dissolve_output))  # Fallback for shapefile output
            logger.info(f"✓ Dissolved blocks: {dissolve_output}")
        except Exception as e:
            logger.error(f"✗ Error merging blocks: {e}")
            success = False
    else:
        logger.info("Skipping merging step")

    # Step 3: Create ejblocks with census/CEJST data
    if not skip_analysis and success:
        logger.info("\n" + "=" * 70)
        logger.info("STEP 3: Create EJ Blocks with Census/CEJST Data")
        logger.info("=" * 70)

        try:
            blocks_path = Path("data/joins/block_dissolve.parquet")
            ejblocks_output = Path("data/joins/ejblocks.parquet")

            # Validation checkpoint: Validate input files
            logger.info("Validating input files for ejblocks creation...")
            validate_file_exists(blocks_path, "Dissolved blocks file")
            validate_file_exists(cejst_path, f"Equity file ({equity_source_key})")
            validate_file_exists(relationship_path, "Relationship file")

            create_ejblocks(
                blocks_path=blocks_path,
                census_api_key=census_api_key,
                cejst_path=cejst_path,
                relationship_file_path=relationship_path,
                output_path=ejblocks_output,
                state_fips=region_config.state_fips,
                region_config=region_config,
                flag=equity_flag,
                assignment=assignment,
                equity_source=equity_source_key,
                census_path=census_path,
            )

            # Validation checkpoint: Validate ejblocks output
            logger.info("Validating ejblocks output...")
            validate_output_file(ejblocks_output)
            import geopandas as gpd

            ejblocks_gdf = gpd.read_parquet(ejblocks_output)
            validate_blocks_data(ejblocks_gdf)

            logger.info(f"✓ Created ejblocks: {ejblocks_output}")

            if results_version:
                from analysis.results import ejblocks_record, input_record, write_record

                record = ejblocks_record(
                    ejblocks_gdf,
                    results_version,
                    description=f"Pipeline run ({source.label}, {equity_flag}, {assignment}).",
                    method={
                        "equity_flag": f"{source.label}, {equity_flag} via "
                        "merging.analysis.create_ejblocks",
                        "equity_source": equity_source_key,
                        "flag": equity_flag,
                        "assignment": (
                            assignment
                            if source.tract_vintage == 2010
                            else "nested (2020 tracts, GEOID20[:11])"
                        ),
                        "population": "2020 P.L. 94-171 P1_001N",
                        "access": "AC_s > 0 for any s <= t (cumulative over trip-time bins)",
                        "trip_times": DEFAULT_TRIP_TIMES,
                    },
                    inputs={
                        "equity": input_record(cejst_path),
                        "relationship_2010_2020": input_record(relationship_path),
                        "ejblocks": input_record(ejblocks_output),
                    },
                    trip_times=DEFAULT_TRIP_TIMES,
                    source=f"src/run_pipeline.py --results-version {results_version} "
                    f"--equity-source {equity_source_key} --equity-flag {equity_flag} "
                    f"--assignment {assignment}",
                )
                logger.info(f"✓ Wrote results: {write_record(record)}")
        except (DataError, ValidationError, ProcessingError) as e:
            logger.error(f"✗ Error creating ejblocks: {e}")
            success = False
        except Exception as e:
            logger.error(f"✗ Unexpected error creating ejblocks: {e}", exc_info=True)
            success = False
    else:
        logger.info("Skipping analysis step")

    # Step 4: Generate visualizations
    if not skip_visualization and success:
        logger.info("\n" + "=" * 70)
        logger.info("STEP 4: Generate Visualizations")
        logger.info("=" * 70)

        ejblocks_path = Path("data/joins/ejblocks.parquet")

        # Check if ejblocks file exists
        if not ejblocks_path.exists():
            if skip_analysis:
                logger.warning(
                    f"⚠ Skipping visualization: {ejblocks_path} does not exist. "
                    "This file is created in Step 3 (analysis), which was skipped. "
                    "Run the pipeline without --skip-analysis to generate visualizations."
                )
            else:
                logger.error(
                    f"✗ Error: {ejblocks_path} does not exist. "
                    "This file should have been created in Step 3 (analysis)."
                )
                success = False
        else:
            try:
                generate_all_figures(
                    ejblocks_path=ejblocks_path,
                    output_dir="figs/",
                )
                logger.info("✓ Visualizations generated")
            except Exception as e:
                logger.error(f"✗ Error generating visualizations: {e}")
                success = False
    else:
        logger.info("Skipping visualization step")

    # Step 5: Generate H3 relationship files
    if not skip_h3 and success:
        logger.info("\n" + "=" * 70)
        logger.info("STEP 5: Generate H3 Relationship Files")
        logger.info("=" * 70)

        try:
            blocks_path = region_config.get_blocks_path(with_nodes=False)
            h3_output = Path(
                f"data/blocks/tl_2020_{region_config.state_fips}_tabblock20_h3_{DEFAULT_H3_RESOLUTION_AREA}.parquet"
            )

            generate_h3_relationship_area(
                blocks_path=blocks_path,
                output_path=h3_output,
                resolution=DEFAULT_H3_RESOLUTION_AREA,
                region_config=region_config,
            )
            logger.info(f"✓ H3 relationship file generated: {h3_output}")
        except Exception as e:
            logger.error(f"✗ Error generating H3 relationship file: {e}")
            success = False
    else:
        logger.info("Skipping H3 processing step")

    # Summary
    logger.info("\n" + "=" * 70)
    logger.info("PIPELINE SUMMARY")
    logger.info("=" * 70)

    if success:
        logger.info("✓ Pipeline completed successfully!")
    else:
        logger.error("✗ Pipeline completed with errors")

    return success


def main():
    """Main function."""
    import argparse

    parser = argparse.ArgumentParser(description="Run the complete analysis pipeline")
    parser.add_argument("--state", default="Maine", help="State name (default: Maine)")
    parser.add_argument(
        "--census-api-key", help="Census API key (default: read from CENSUS_API_KEY env var)"
    )
    parser.add_argument(
        "--skip-walk-times", action="store_true", help="Skip walk time calculation step"
    )
    parser.add_argument("--skip-merging", action="store_true", help="Skip merging step")
    parser.add_argument(
        "--skip-analysis", action="store_true", help="Skip analysis step (census/CEJST)"
    )
    parser.add_argument("--skip-visualization", action="store_true", help="Skip visualization step")
    parser.add_argument("--skip-h3", action="store_true", help="Skip H3 processing step")
    parser.add_argument(
        "--n-jobs",
        type=int,
        default=-1,
        help="Number of parallel workers for walk time calculation (-1 = all CPUs, 1 = serial)",
    )

    parser.add_argument(
        "--results-version",
        help="Write results/<version>/results.json (2x2 at 10 and 60 min, MANOVA) "
        "in the analysis step",
    )
    parser.add_argument(
        "--equity-source",
        choices=list(EQUITY_SOURCES),
        default="cejst1",
        help="Equity layer: cejst1 (v1, default), cejst2 or eji2024",
    )
    parser.add_argument(
        "--equity-flag",
        choices=["TC", "SN_C", "RPL_EJI"],
        default=None,
        help="Tract flag (default: TC for cejst1, SN_C for cejst2, RPL_EJI for eji2024)",
    )
    parser.add_argument(
        "--assignment", choices=["ceil_weighted", "largest_overlap"], default="ceil_weighted"
    )

    args = parser.parse_args()

    success = run_pipeline(
        state=args.state,
        census_api_key=args.census_api_key,
        skip_walk_times=args.skip_walk_times,
        skip_merging=args.skip_merging,
        skip_analysis=args.skip_analysis,
        skip_visualization=args.skip_visualization,
        skip_h3=args.skip_h3,
        n_jobs=args.n_jobs,
        results_version=args.results_version,
        equity_flag=args.equity_flag,
        assignment=args.assignment,
        equity_source_key=args.equity_source,
    )

    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
