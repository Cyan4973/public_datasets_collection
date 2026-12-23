#!/usr/bin/env bash
# Metadata-only discovery that produced scripts/raw_tiffs.tsv (sha256 column empty).
#
# Fetches File List.json of BioImage Archive S-BIAD873 (about 5.9 MB, 24,547
# entries; the first fetch sometimes comes back empty, so it is retried), then
# selects CombPlex_data/MIBI_compression_experiment/Raw/<FOV>/<channel>.tiff with
# size exactly 2,097,422 bytes and a single-antibody channel (CD45, CD8, HLA-DR,
# Ki67, Pan-Keratin, SMA, dsDNA, p53), excluding FOV Slide_238_440-2 whose 7
# single-antibody images are byte-identical copies of Slide_238_250-2. The
# combinatorial channels (144_*, 147_*, 153_*), the Clean/ tree and the 4 small
# compressed dsDNA.tif files are not selected. SHA-256 pins are filled from the
# first verified full download with `scripts/combplex_mibi.py pin-sha`.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="bia_sbiad873_combplex_mibitof_raw_ion_counts_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
OUT_DIR="$DATA_ROOT/discovery/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/combplex_mibi.py"
URL="https://www.ebi.ac.uk/biostudies/files/S-BIAD873/File%20List.json"

mkdir -p "$OUT_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/discover.$RUN_TS.log" "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discovery start dataset=$DATASET_ID"
for attempt in 1 2 3 4 5 6; do
  curl --fail --silent --show-error --location --retry 10 --retry-delay 20 --retry-all-errors \
    --max-time 600 --output "$OUT_DIR/File_List.json" "$URL" && [[ -s "$OUT_DIR/File_List.json" ]] && break
  sleep $((attempt * 15))
done
[[ -s "$OUT_DIR/File_List.json" ]] || { echo "ERROR: empty File List.json" >&2; exit 1; }
python3 -I "$PY" make-pins "$OUT_DIR/File_List.json" > "$OUT_DIR/raw_tiffs.tsv"
echo "pins written to $OUT_DIR/raw_tiffs.tsv ($(($(wc -l < "$OUT_DIR/raw_tiffs.tsv") - 1)) files); compare with $RECIPE_DIR/scripts/raw_tiffs.tsv"
echo "[$(date -Is)] discovery done dataset=$DATASET_ID"
