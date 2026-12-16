#!/usr/bin/env bash
# Fetch the 1,023 full MER MIMOS II Moessbauer EDR products pinned in
# sources.tsv (547 Opportunity/MER-1 + 476 Spirit/MER-2; each a 163,840-byte
# .dat plus its ~21 KB detached PDS3 .lbl), plus the four pinned metadata files
# (two index.tab, two volume MD5 manifests) used to derive sources.tsv.
#
# Validation: metadata SHA-256 pins; sources.tsv must be byte-identical to the
# plan re-derived from those metadata files; every .dat/.lbl must match its
# volume-manifest MD5 and the .dat its pinned size; every label is parsed and
# must describe a 5 x 32768-byte MB_EDR product of the right rover whose
# MOESSBAUER_SPECTRA_1/_2 arrays are 3-byte LSB_INTEGER (6,5,512)/(7,5,512)
# blocks inside the file. The host answers bad names with an HTTP 200 HTML
# page, so transport success alone is never trusted.
# Resumable: validated files are kept, partial .part files are resumed.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_mer_mb_edr_moessbauer_spectra_i32"
SOURCES="$RECIPE_DIR/sources.tsv"
DOWNLOAD_DIR="$DATA_DIR/downloads/$CANDIDATE_ID"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
PARALLEL="${DOWNLOAD_PARALLEL:-4}"
HOST="https://pds-geosciences.wustl.edu/mer"
EXPECTED_PRODUCTS=1023
EXPECTED_DAT_BYTES=167608320
EXPECTED_SOURCES_SHA256="9e2d79a32171b3d7df4913202303e8b57ec60342fb5e4500bcd01d4e992f916d"

mkdir -p "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/mer1" "$DOWNLOAD_DIR/mer2" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start candidate=$CANDIDATE_ID"

actual_sha="$(sha256sum "$SOURCES" | cut -d' ' -f1)"
[[ "$actual_sha" == "$EXPECTED_SOURCES_SHA256" ]] || { echo "FATAL: sources.tsv SHA-256 changed: $actual_sha" >&2; exit 1; }

# --- pinned metadata -------------------------------------------------------
fetch_meta() {
  local url="$1" out="$2" sha="$3"
  if [[ ! -f "$out" ]] || [[ "$(sha256sum "$out" | cut -d' ' -f1)" != "$sha" ]]; then
    rm -f "$out" "$out.part"
    curl -fL -sS --retry 5 --retry-delay 3 --retry-all-errors --max-time 300 \
      --max-filesize 5000000 -o "$out.part" "$url"
    mv "$out.part" "$out"
  fi
  [[ "$(sha256sum "$out" | cut -d' ' -f1)" == "$sha" ]] || {
    echo "FATAL: $url changed upstream (sha256 mismatch); re-run discover.sh and repin" >&2; exit 1; }
  echo "meta_ok $(basename "$out")"
}
fetch_meta "$HOST/mer1-m-mb-2-edr-ops-v1/mer1mb_0xxx/index/index.tab" "$DOWNLOAD_DIR/meta/mer1_index.tab" \
  "ba179211daca503c85cdc1f72a157c3f142df5ac46254088002220ea68a04d95"
fetch_meta "$HOST/mer2-m-mb-2-edr-ops-v1/mer2mb_0xxx/index/index.tab" "$DOWNLOAD_DIR/meta/mer2_index.tab" \
  "8fd00be4286b9d10e139acfb7dcbc8050cfcab8d4d0147c9728bb057d9e860ce"
fetch_meta "$HOST/mer1-m-mb-2-edr-ops-v1/mer1mb_0xxx_260807.md5" "$DOWNLOAD_DIR/meta/mer1.md5" \
  "1c77f040b5b0bb7e9763e4ec081adbe5a9ddb37daaa0ac021d9ce348a948a695"
fetch_meta "$HOST/mer2-m-mb-2-edr-ops-v1/mer2mb_0xxx_260807.md5" "$DOWNLOAD_DIR/meta/mer2.md5" \
  "2234bd09cd353b5fbfeb0b6e9afdd405de76fa5fc49e01d92b1afd41319296c1"

# The pinned plan must be exactly what the pinned metadata yields.
python3 -I "$RECIPE_DIR/scripts/mb.py" plan \
  "$DOWNLOAD_DIR/meta/mer1_index.tab" "$DOWNLOAD_DIR/meta/mer1.md5" \
  "$DOWNLOAD_DIR/meta/mer2_index.tab" "$DOWNLOAD_DIR/meta/mer2.md5" "$DOWNLOAD_DIR/meta/sources.rederived.tsv"
cmp -s "$DOWNLOAD_DIR/meta/sources.rederived.tsv" "$SOURCES" || { echo "FATAL: sources.tsv differs from re-derived plan" >&2; exit 1; }

python3 -I - "$SOURCES" "$EXPECTED_PRODUCTS" "$EXPECTED_DAT_BYTES" <<'PY'
import csv, re, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8", newline=""), delimiter="\t"))
if len(rows) != int(sys.argv[2]) or [int(r["ordinal"]) for r in rows] != list(range(1, len(rows) + 1)):
    raise SystemExit("pinned product count or order changed")
if sum(int(r["dat_bytes"]) for r in rows) != int(sys.argv[3]):
    raise SystemExit("pinned byte total changed")
for r in rows:
    pre = f"https://pds-geosciences.wustl.edu/mer/{r['rover']}-m-mb-2-edr-ops-v1/{r['rover']}mb_0xxx/data/sol{int(r['sol']):04d}/"
    if not re.fullmatch(r"[12]b\d{9}edr[a-z0-9_]{4}n\d{4}n0m1\.dat", r["dat_name"]):
        raise SystemExit(f"unsafe product name {r['dat_name']}")
    if r["dat_url"] != pre + r["dat_name"] or r["lbl_url"] != pre + r["lbl_name"] or r["lbl_name"] != r["dat_name"][:-4] + ".lbl":
        raise SystemExit(f"non-official or inconsistent URL for {r['dat_name']}")
print(f"source_plan=ok products={len(rows)} dat_bytes={sum(int(r['dat_bytes']) for r in rows)}")
PY

# --- products --------------------------------------------------------------
fetch_one() {
  local target="$1" url="$2" md5="$3" size="$4"
  if [[ -f "$target" ]] && [[ "$(md5sum "$target" | cut -d' ' -f1)" == "$md5" ]]; then
    return 0
  fi
  rm -f "$target"
  local attempt
  for attempt in 1 2 3 4; do
    if [[ "$size" != "-" && -f "$target.part" && "$(stat -c %s "$target.part")" -gt "$size" ]]; then
      rm -f "$target.part"
    fi
    curl -fL -sS -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
      --max-filesize 400000 -o "$target.part" "$url" || true
    if [[ -f "$target.part" ]] && [[ "$(md5sum "$target.part" | cut -d' ' -f1)" == "$md5" ]]; then
      mv "$target.part" "$target"
      echo "fetched $(basename "$target")"
      return 0
    fi
    if [[ -f "$target.part" ]]; then
      if head -c 256 "$target.part" | grep -qi '<html\|<!doctype'; then
        echo "html_error_page attempt=$attempt $url" >&2
        rm -f "$target.part"
      elif [[ "$size" == "-" || "$(stat -c %s "$target.part")" -ge "$size" ]]; then
        echo "md5_mismatch attempt=$attempt $url" >&2
        rm -f "$target.part"
      fi
    fi
    sleep 2
  done
  echo "FAILED $url" >&2
  return 1
}
export -f fetch_one

tail -n +2 "$SOURCES" | awk -F'\t' -v d="$DOWNLOAD_DIR" \
  '{print d "/" $2 "/" $5 "\t" $6 "\t" $7 "\t" $11; print d "/" $2 "/" $8 "\t" $9 "\t" $10 "\t-"}' \
  | xargs -P "$PARALLEL" -n 1 -d '\n' bash -c 'IFS=$'"'"'\t'"'"' read -r t u m s <<< "$1"; fetch_one "$t" "$u" "$m" "$s"' _

# --- semantic validation of every payload ----------------------------------
python3 -I "$RECIPE_DIR/scripts/mb.py" check "$SOURCES" "$DOWNLOAD_DIR"

total="$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "download_dir_bytes=$total"
echo "[$(date -Is)] download done candidate=$CANDIDATE_ID"
