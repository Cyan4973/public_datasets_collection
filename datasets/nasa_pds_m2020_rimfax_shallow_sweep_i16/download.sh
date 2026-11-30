#!/usr/bin/env bash
# Fetch the pinned Mars 2020 RIMFAX config-26 traverse EDR products listed in
# sources.tsv (each a .DAT science table plus its PDS4 .xml label) and
# validate every file against its pinned size and bundle MD5, and every label
# against the kept configuration (config_id 26, 12.5 MHz gate, 305 SignedMSB2
# samples per sounding, records x 610 bytes == DAT size). Resumable: re-runs
# keep validated files and resume partial .part files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_m2020_rimfax_shallow_sweep_i16"
SOURCES="$RECIPE_DIR/sources.tsv"
DOWNLOAD_DIR="$DATA_DIR/downloads/$CANDIDATE_ID"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
PARALLEL="${DOWNLOAD_PARALLEL:-4}"
EXPECTED_PRODUCTS=499
EXPECTED_DAT_BYTES=254858610
EXPECTED_SOURCES_SHA256="2d7b6a58faf6ebe04e4c6086b0f9418759b6e9fadb17646d3646740f78b5c076"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start candidate=$CANDIDATE_ID"

actual_sha="$(sha256sum "$SOURCES" | cut -d' ' -f1)"
[[ "$actual_sha" == "$EXPECTED_SOURCES_SHA256" ]] || { echo "sources.tsv SHA-256 changed: $actual_sha" >&2; exit 1; }

# Validate the source plan before any network I/O.
python3 - "$SOURCES" "$EXPECTED_PRODUCTS" "$EXPECTED_DAT_BYTES" <<'PY'
import csv, re, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8", newline=""), delimiter="\t"))
if len(rows) != int(sys.argv[2]) or [int(r["ordinal"]) for r in rows] != list(range(1, len(rows) + 1)):
    raise SystemExit("pinned product count or order changed")
if sum(int(r["dat_bytes"]) for r in rows) != int(sys.argv[3]):
    raise SystemExit("pinned byte total changed")
prefix = "https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_rimfax/data_raw/sol_"
pat = re.compile(r"XM\d_\d{4}_\d{10}EDR\d{7}[0-9A-Z_]{4}_[0-9A-F]{2}[A-Z0-9]1rfax\d{5}J\d{2}\.DAT")
for r in rows:
    dat, xml = r["dat_name"], r["xml_name"]
    if not pat.fullmatch(dat) or xml != dat[:-4] + ".xml":
        raise SystemExit(f"unsafe product name {dat}")
    if r["dat_url"] != f"{prefix}{int(r['sol']):05d}/{dat}" or r["xml_url"] != f"{prefix}{int(r['sol']):05d}/{xml}":
        raise SystemExit(f"non-official or inconsistent URL for {dat}")
    if not (re.fullmatch(r"[0-9a-f]{32}", r["dat_md5"]) and re.fullmatch(r"[0-9a-f]{32}", r["xml_md5"])):
        raise SystemExit(f"bad pinned MD5 for {dat}")
    if int(r["dat_bytes"]) != int(r["records"]) * 610:
        raise SystemExit(f"inconsistent size for {dat}")
if len({r["dat_name"] for r in rows}) != len(rows):
    raise SystemExit("duplicate product")
print(f"source_plan=ok products={len(rows)} dat_bytes={sum(int(r['dat_bytes']) for r in rows)}")
PY

# fetch_one NAME URL SIZE MD5 (SIZE '-' = unknown: label files are checked by MD5 only)
fetch_one() {
  local name="$1" url="$2" size="$3" md5="$4"
  local target="$DOWNLOAD_DIR/$name"
  if [[ -f "$target" ]] && [[ "$(md5sum "$target" | cut -d' ' -f1)" == "$md5" ]]; then
    echo "cache_hit $name"
    return 0
  fi
  rm -f "$target"
  local attempt
  for attempt in 1 2 3; do
    if [[ "$size" != "-" && -f "$target.part" && "$(stat -c %s "$target.part")" -gt "$size" ]]; then
      rm -f "$target.part"
    fi
    curl -fL -sS -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
      --max-filesize 20000000 -o "$target.part" "$url" || true
    if [[ -f "$target.part" ]] && { [[ "$size" == "-" ]] || [[ "$(stat -c %s "$target.part")" == "$size" ]]; }; then
      if [[ "$(md5sum "$target.part" | cut -d' ' -f1)" == "$md5" ]]; then
        mv "$target.part" "$target"
        echo "fetched $name"
        return 0
      fi
      echo "md5_mismatch attempt=$attempt $name" >&2
      rm -f "$target.part"
    fi
  done
  echo "FAILED $name" >&2
  return 1
}
export -f fetch_one
export DOWNLOAD_DIR

# Columns: 5 dat_name, 6 dat_url, 7 dat_bytes, 8 dat_md5, 9 xml_name, 10 xml_url, 11 xml_md5
tail -n +2 "$SOURCES" | awk -F'\t' '{print $9 "\t" $10 "\t-\t" $11; print $5 "\t" $6 "\t" $7 "\t" $8}' \
  | xargs -P "$PARALLEL" -L 1 bash -c 'fetch_one "$@"' _

# Semantic validation of every payload (label configuration, record layout,
# non-constant table) and a durable inventory.
python3 "$RECIPE_DIR/scripts/rimfax.py" validate --sources "$SOURCES" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done candidate=$CANDIDATE_ID"
