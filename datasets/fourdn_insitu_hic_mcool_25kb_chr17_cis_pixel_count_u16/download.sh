#!/usr/bin/env bash
# Range-fetch, from the 77 pinned 4DN DCIC GRCh38 in situ Hi-C mcool files
# (one merged-replicates file per lab x biosource x condition; Dixon lab,
# Casellas lab, HCT116 RAD21-AID, non-crosslinked Hi-C and primary donor
# tissue excluded), only the
# HDF5 metadata, the /resolutions/25000 chroms + indexes datasets and the
# pixels/bin2_id + pixels/count chunks covering the chr17 row block
# [bin1_offset[chrom_offset[16]], bin1_offset[chrom_offset[17]]). Also fetches
# the portal selection JSON (selection re-check) and the AWS Open Data
# Registry entry (license evidence). Network I/O is curl only; Python only
# parses what curl fetched and lists the next blocks.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fourdn_insitu_hic_mcool_25kb_chr17_cis_pixel_count_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/4dnucleome.yaml"
PORTAL_URL="https://data.4dnucleome.org/search/?type=FileProcessed&file_format.file_format=mcool&status=released&genome_assembly=GRCh38&track_and_facet_info.experiment_type=in+situ+Hi-C&limit=all&sort=accession&format=json&field=accession&field=file_size&field=md5sum&field=open_data_url&field=track_and_facet_info&field=genome_assembly&field=file_type&field=status&field=date_created"
USER_AGENT="openzl-public-datasets-fourdn-mcool-count/1.0"
MAX_META_ROUNDS=40
PARALLEL=8

mkdir -p "$DOWNLOAD_DIR/blocks" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 "$RECIPE_DIR/scripts/fourdn_mcool_count.py")
FETCH_RANGE="$RECIPE_DIR/scripts/fetch_range.sh"
die() { echo "ERROR: $*" >&2; exit 1; }

python3 "$RECIPE_DIR/scripts/selftest.py"

small_get() {  # small_get URL OUT MAXBYTES
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize "$3" --user-agent "$USER_AGENT" --output "$2.part" "$1" < /dev/null
  mv "$2.part" "$2"
}

# 1. License evidence: AWS Open Data Registry entry of the 4DN bucket.
small_get "$REGISTRY_URL" "$DOWNLOAD_DIR/4dnucleome.yaml" 1000000
"${TOOL[@]}" check-license "$DOWNLOAD_DIR/4dnucleome.yaml"

# 2. Current portal metadata: every pinned file must still be the selected,
#    unchanged file of its group, and no pinned accession may appear in the
#    accepted 4DN recipes (fourdn_rpe1_dixon_mcool_25kb_pixel_bin2_id_u32,
#    fourdn_hct116_rad21aid_hic_pairs_positions_i32).
small_get "$PORTAL_URL" "$DOWNLOAD_DIR/portal_insitu_hic_grch38_mcool.json" 20000000
"${TOOL[@]}" check-portal "$DOWNLOAD_DIR/portal_insitu_hic_grch38_mcool.json" \
  --recipe-dir "$RECIPE_DIR" --repo-root "$REPO_ROOT"

# 3. Liveness: one-byte range GET of the first pinned file.
first_url="$(sed -n 2p "$RECIPE_DIR/scripts/selection.tsv" | cut -f11)"
code="$(curl --silent --location --output /dev/null --write-out '%{http_code}' --range 0-0 \
  --max-time 60 --retry 3 --user-agent "$USER_AGENT" "$first_url" < /dev/null || true)"
[ "$code" = "206" ] || die "liveness check of $first_url returned HTTP $code"

# 4. Block rounds: every file reports the aligned 128 KiB blocks its HDF5
#    walk needs next (metadata as discovered, all missing chunk B-tree nodes
#    of the chr17 span at once; then all covering bin2_id and count chunk
#    blocks). Converges in about 5-8 rounds.
complete=0
for round in $(seq 1 "$MAX_META_ROUNDS"); do
  set +e
  "${TOOL[@]}" meta-plan --downloads "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"
  status=$?
  set -e
  if [ "$status" = 0 ]; then
    complete=1
    break
  fi
  [ "$status" = 3 ] || exit "$status"
  echo "round=$round blocks=$(wc -l < "$DOWNLOAD_DIR/block_requests.tsv") bytes_so_far=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
  tr '\t' '\n' < "$DOWNLOAD_DIR/block_requests.tsv" \
    | xargs -d '\n' -n 6 -P "$PARALLEL" bash "$FETCH_RANGE"
done
[ "$complete" = 1 ] || die "HDF5 structures did not resolve within $MAX_META_ROUNDS rounds"

# 5. Semantic validation of every file's chr17 block (cooler attributes,
#    GRCh38 chroms, fixed-bin lattice, integer count dtype, CSR framing,
#    upper triangle, counts >= 1) and classification keep /
#    skip_duplicate_pixels / skip_unsorted_rows / skip_overflow / skip_hollow
#    -> inventory.tsv.
"${TOOL[@]}" inventory --downloads "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
