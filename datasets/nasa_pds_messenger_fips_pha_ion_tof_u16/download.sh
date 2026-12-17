#!/usr/bin/env bash
# Fetch the 124 pinned MESSENGER EPPS/FIPS daily PHA EDR products
# (FIPP_PyyyydddEDR_V1 .DAT + .LBL) listed in sources.tsv plus
# LABEL/FIPS_PHA.FMT: 1,668,952,520 bytes total (largest DAT 75.8 MB).
# Every file is checked against its pinned byte size and the MD5 published in
# the volume manifest CHECKSUM.TXT; then the FMT column layout and every label
# (FIXED_LENGTH 38-byte records, FILE_RECORDS == ROWS == size / 38,
# FIPS_PHA.FMT, DATA_SET_ID, MERCURY ORBIT phase) are validated.
# Resumable: validated files are kept, partial .part files resumed.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_messenger_fips_pha_ion_tof_u16"
SOURCES="$RECIPE_DIR/sources.tsv"
DOWNLOAD_DIR="$DATA_DIR/downloads/$CANDIDATE_ID"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
PARALLEL="${DOWNLOAD_PARALLEL:-4}"
EXPECTED_PRODUCTS=124
EXPECTED_BYTES=1668947861
EXPECTED_SOURCES_SHA256="abe3b0fb511562d5c4081c633e2c89993aaead32ff91c2964e58372813f6de7e"
FMT_URL="https://pds-ppi.igpp.ucla.edu/data/MESS-E_V_H_SW-EPPS-2-FIPS-RAWDATA-V2.0/LABEL/FIPS_PHA.FMT"
FMT_BYTES=4659
FMT_MD5="ff97b204eb2e716ba93438ec38954104"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start candidate=$CANDIDATE_ID"

actual_sha="$(sha256sum "$SOURCES" | cut -d' ' -f1)"
[[ "$actual_sha" == "$EXPECTED_SOURCES_SHA256" ]] || { echo "sources.tsv SHA-256 changed: $actual_sha" >&2; exit 1; }

# Validate the source plan before any network I/O.
python3 -I - "$RECIPE_DIR/scripts" "$SOURCES" "$EXPECTED_PRODUCTS" "$EXPECTED_BYTES" <<'PY'
import sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import fips_pha
rows = fips_pha.load_sources(sys.argv[2])
total = sum(int(r["dat_bytes"]) + int(r["lbl_bytes"]) for r in rows)
if len(rows) != int(sys.argv[3]) or total != int(sys.argv[4]):
    raise SystemExit(f"pinned plan changed: products={len(rows)} bytes={total}")
if not all(r["mission_phase"].startswith("MERCURY ORBIT") for r in rows):
    raise SystemExit("non-orbit product in plan")
print(f"source_plan=ok products={len(rows)} bytes={total} rows={sum(int(r['rows']) for r in rows)}")
PY

fetch_one() {
  local name="$1" url="$2" size="$3" md5="$4"
  local target="$DOWNLOAD_DIR/$name"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]] && [[ "$(md5sum "$target" | cut -d' ' -f1)" == "$md5" ]]; then
    echo "cache_hit $name"
    return 0
  fi
  rm -f "$target"
  local attempt
  for attempt in 1 2 3; do
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -gt "$size" ]]; then
      rm -f "$target.part"
    fi
    if [[ ! -f "$target.part" || "$(stat -c %s "$target.part")" -lt "$size" ]]; then
      curl -fL -sS -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
        --max-filesize 200000000 -o "$target.part" "$url" || true
    fi
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" == "$size" ]]; then
      if [[ "$(md5sum "$target.part" | cut -d' ' -f1)" == "$md5" ]]; then
        mv "$target.part" "$target"
        echo "fetched $name"
        return 0
      fi
      echo "md5_mismatch attempt=$attempt $name" >&2
      rm -f "$target.part"
    elif [[ -f "$target.part" ]] && head -c 64 "$target.part" | grep -qai '<html\|<!doctype'; then
      echo "html_error_page attempt=$attempt $name" >&2
      rm -f "$target.part"
    fi
  done
  echo "FAILED $name" >&2
  return 1
}
export -f fetch_one
export DOWNLOAD_DIR

fetch_one FIPS_PHA.FMT "$FMT_URL" "$FMT_BYTES" "$FMT_MD5"

# One line per file: name, url, size, md5 (columns: 6 dat_url, 7 dat_bytes,
# 8 dat_md5, 9 lbl_url, 10 lbl_bytes, 11 lbl_md5). Labels first (small).
tail -n +2 "$SOURCES" | awk -F'\t' '{ n = split($9, b, "/"); print b[n] "\t" $9 "\t" $10 "\t" $11 }' \
  | xargs -P "$PARALLEL" -L 1 bash -c 'fetch_one "$@"' _
tail -n +2 "$SOURCES" | awk -F'\t' '{ n = split($6, a, "/"); print a[n] "\t" $6 "\t" $7 "\t" $8 }' \
  | xargs -P "$PARALLEL" -L 1 bash -c 'fetch_one "$@"' _

# Sizes and MD5s were checked per file above; re-check layout and labels.
python3 -I "$RECIPE_DIR/scripts/fips_pha.py" check --skip-md5 --sources "$SOURCES" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done candidate=$CANDIDATE_ID"
