#!/usr/bin/env bash
# Metadata-only discovery that documents how selection.tsv was resolved
# (2026-12-24). It downloads no FITS payload: it reads the publisher's bulk
# curl script, sorts the 285 daily file names, keeps every 5th file starting
# with the first (content-blind), HEADs each kept file for its size and reads
# the first 8,640 bytes for NAXIS2/PRODUCT. Output goes to
# $DATA_DIR/discovery/<id>/selection.discovered.tsv for comparison with the
# committed selection.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="lambda_cobe_dirbe_cio_band6_25um_photometry_f32"
OUT="$DATA_ROOT/discovery/$DATASET_ID"
mkdir -p "$OUT/headers"
BASE="https://lambda.gsfc.nasa.gov/data/cobe/dirbe/cio"

curl -fsSL --retry 5 --max-time 120 -o "$OUT/dirbe_cio_data_curl.sh" \
  "https://lambda.gsfc.nasa.gov/product/cobe/dirbe_cio_data_curl.sh"
grep -o 'DIRBE_CIO_P3B_[0-9]\{5\}\.FITS https' "$OUT/dirbe_cio_data_curl.sh" \
  | cut -d' ' -f1 | sort -u > "$OUT/all_files.txt"
echo "publisher list: $(wc -l < "$OUT/all_files.txt") files"
# Every 5th file, minus the days pinned in excluded.tsv (Phot06 entirely
# publisher sentinels; established by full-file/range reads, see README).
awk 'NR % 5 == 1' "$OUT/all_files.txt" \
  | grep -vxF -f <(awk -F'\t' 'NR>1{print $1}' "$(dirname "${BASH_SOURCE[0]}")/excluded.tsv") > "$OUT/kept_files.txt"

printf 'filename\tyyddd\tsize_bytes\tnaxis2\turl\n' > "$OUT/selection.discovered.tsv"
while read -r f; do
  size="$(curl -fsSIL --retry 5 --retry-delay 3 --max-time 60 "$BASE/$f" | tr -d '\r' \
    | awk 'tolower($1)=="content-length:"{l=$2} END{print l}')"
  curl -fsSL --retry 5 --retry-delay 3 --max-time 60 -r 0-8639 -o "$OUT/headers/$f" "$BASE/$f"
  naxis2="$(python3 -I -c 'import sys; b=open(sys.argv[1],"rb").read(); i=b.find(b"NAXIS2  =",2880); print(int(b[i+10:i+30]))' "$OUT/headers/$f")"
  printf '%s\t%s\t%s\t%s\t%s\n' "$f" "${f:14:5}" "$size" "$naxis2" "$BASE/$f" >> "$OUT/selection.discovered.tsv"
  sleep 0.5
done < "$OUT/kept_files.txt"
diff "$OUT/selection.discovered.tsv" "$(dirname "${BASH_SOURCE[0]}")/selection.tsv" && echo "selection.tsv reproduced"
