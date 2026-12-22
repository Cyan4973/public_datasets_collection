#!/usr/bin/env bash
# Documents how files.tsv was resolved: paginated anonymous S3 listing of the
# SSCx campaign ae0e75e96c (stage_2_1st_connected_iteration), reduced to one
# row per simulation (spikes.h5 + simulation_config.json, key, size, MD5 ETag).
# Metadata only (~1.3 MB of XML); no payload is downloaded.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRATCH="${SCRATCH:-/tmp/autocollect/openbluebrain_sscx_sonata_sim_spike_times_f64/discover_listing}"
# shellcheck source=scripts/listing_lib.sh
. "$RECIPE_DIR/scripts/listing_lib.sh"

fetch_campaign_listing "$SCRATCH"
python3 -I -B "$RECIPE_DIR/scripts/s3_listing.py" pins "$SCRATCH" "$RECIPE_DIR/files.tsv"
