#!/usr/bin/env bash
# Fetch the 24 pinned TESS sector-40 2-min SPOC target pixel files plus the NASA
# science-data license page. Resumable; validates size, MD5 and FITS schema.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mast_tess_spoc_tpf_raw_cnts_i32"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
FITS_DIR="$DOWNLOAD_DIR/fits"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SELECTION="$RECIPE_DIR/selection.tsv"
INVENTORY="$DOWNLOAD_DIR/download_inventory.tsv"
MAST_DOWNLOAD="https://mast.stsci.edu/api/v0.1/Download/file/?uri=mast:TESS/product"
LICENSE_URL="https://science.data.nasa.gov/about/license"
EXPECTED_FILES=24
EXPECTED_BYTES=1194117120
UA="openzl-public-datasets/1.0"

mkdir -p "$FITS_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

[[ -s "$SELECTION" ]] || { echo "missing pinned selection $SELECTION" >&2; exit 1; }
rows="$(($(wc -l < "$SELECTION") - 1))"
[[ "$rows" == "$EXPECTED_FILES" ]] || { echo "selection has $rows rows, expected $EXPECTED_FILES" >&2; exit 1; }
sel_bytes="$(awk -F'\t' 'NR>1 {s+=$3} END {printf "%d", s}' "$SELECTION")"
[[ "$sel_bytes" == "$EXPECTED_BYTES" ]] || { echo "selection bytes $sel_bytes != $EXPECTED_BYTES" >&2; exit 1; }

# License evidence (small page; refreshed each run, validated by phrase).
license="$DOWNLOAD_DIR/nasa_science_data_license.html"
curl --fail --silent --show-error --location --retry 5 --retry-all-errors --retry-delay 3 \
  --connect-timeout 30 --max-time 300 --max-filesize 5000000 --user-agent "$UA" \
  --output "$license.part" "$LICENSE_URL"
mv "$license.part" "$license"
python3 -I - "$license" <<'PY'
import html, re, sys
text = re.sub(r"<[^>]+>", " ", html.unescape(open(sys.argv[1], errors="replace").read()))
text = re.sub(r"\s+", " ", text).lower()
for phrase in ("licensed as creative commons zero", "no restrictions on the usage of these data"):
    if phrase not in text:
        raise SystemExit(f"NASA license page lacks expected phrase: {phrase!r}")
print("NASA science data CC0 statement validated")
PY

printf 'tic_id\tfilename\tsize_bytes\tmd5\tsha256\n' > "$INVENTORY.part"
total=0
while IFS=$'\t' read -r tic filename size md5 _camera _ccd _tmag _naxis1 _naxis2 _dstart; do
  target="$FITS_DIR/$filename"
  part="$target.part"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    echo "reuse $filename"
  else
    rm -f "$target"
    if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$size" ]]; then rm -f "$part"; fi
    if [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; then
      echo "fetch $filename ($size bytes)"
      curl --globoff --fail --location --silent --show-error -C - \
        --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
        --output "$part" "$MAST_DOWNLOAD/$filename"
    fi
    got="$(stat -c %s "$part")"
    [[ "$got" == "$size" ]] || { echo "size mismatch $filename got=$got expected=$size" >&2; exit 1; }
    mv "$part" "$target"
  fi
  [[ "$(head -c 9 "$target")" == "SIMPLE  =" ]] || { echo "not a FITS file: $filename" >&2; rm -f "$target"; exit 1; }
  got_md5="$(md5sum "$target" | awk '{print $1}')"
  if [[ "$got_md5" != "$md5" ]]; then
    echo "MD5 mismatch $filename got=$got_md5 expected=$md5; removed" >&2
    rm -f "$target"
    exit 1
  fi
  python3 -I "$RECIPE_DIR/scripts/tpf.py" check "$SELECTION" "$target"
  sha="$(sha256sum "$target" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\n' "$tic" "$filename" "$size" "$md5" "$sha" >> "$INVENTORY.part"
  total=$((total + size))
done < <(tail -n +2 "$SELECTION")

[[ "$total" == "$EXPECTED_BYTES" ]] || { echo "downloaded bytes $total != $EXPECTED_BYTES" >&2; exit 1; }
mv "$INVENTORY.part" "$INVENTORY"
echo "downloaded_files=$EXPECTED_FILES downloaded_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
