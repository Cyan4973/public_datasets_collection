#!/usr/bin/env bash
# Fetch the 3,404 pinned MSL CheMin EEA products listed in sources.tsv (each a
# 16,684-byte .dat plus its ~7.5 KB detached .lbl; 82,225,521 bytes total) and
# validate every file against its pinned size and volume-manifest MD5, then
# validate every label (PDS3 layout, CHEMIN_EEA, APID 153 ChmnEnergyAll,
# 300-byte housekeeping row + 4096 x MSB uint32 histogram,
# COMPLETE_CHECKSUM_PASS). The host answers bad names with an HTTP 200 HTML
# page, so transport success is never trusted.
# Resumable: re-runs skip files already present with the pinned size and MD5.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_msl_chemin_eea_energy_histogram_counts_u32"
SOURCES="$RECIPE_DIR/sources.tsv"
DOWNLOAD_DIR="$DATA_DIR/downloads/$CANDIDATE_ID"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
PARALLEL="${DOWNLOAD_PARALLEL:-6}"
EXPECTED_PRODUCTS=3404
EXPECTED_BYTES=82225521
EXPECTED_SOURCES_SHA256="4acc004853b84decfa7b252e21871c8699a43d0183f6c623c6dc3e2028d8699c"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start candidate=$CANDIDATE_ID"

actual_sha="$(sha256sum "$SOURCES" | cut -d' ' -f1)"
[[ "$actual_sha" == "$EXPECTED_SOURCES_SHA256" ]] || { echo "sources.tsv SHA-256 changed: $actual_sha" >&2; exit 1; }

# Validate the source plan before any network I/O; emit the fetch list.
FETCH_LIST="$LOG_DIR/fetch_list.tsv"
python3 -I - "$SOURCES" "$EXPECTED_PRODUCTS" "$EXPECTED_BYTES" > "$FETCH_LIST" <<'PY'
import csv, re, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8", newline=""), delimiter="\t"))
if len(rows) != int(sys.argv[2]) or [int(r["ordinal"]) for r in rows] != list(range(1, len(rows) + 1)):
    raise SystemExit("pinned product count or order changed")
total = sum(int(r["dat_bytes"]) + int(r["lbl_bytes"]) for r in rows)
if total != int(sys.argv[3]):
    raise SystemExit(f"pinned byte total changed: {total}")
base = "https://pds-geosciences.wustl.edu/msl/msl-m-chemin-2-edr-v1/mslcmn_0xxx/data/sol"
for r in rows:
    pid = r["product_id"]
    if not re.fullmatch(r"cm[ab]_\d{9}eea\d{11}ch\d{5}m\d", pid):
        raise SystemExit(f"unsafe product id {pid}")
    stem = f"{base}{int(r['sol']):05d}/{pid}"
    if r["dat_url"] != stem + ".dat" or r["lbl_url"] != stem + ".lbl":
        raise SystemExit(f"non-official or inconsistent URL for {pid}")
    if int(r["dat_bytes"]) != 16684 or not 1000 < int(r["lbl_bytes"]) < 100000:
        raise SystemExit(f"bad pinned size for {pid}")
    for k in ("dat_md5", "lbl_md5"):
        if not re.fullmatch(r"[0-9a-f]{32}", r[k]):
            raise SystemExit(f"bad pinned {k} for {pid}")
    for ext in ("lbl", "dat"):
        print(f"{pid}.{ext}\t{r[ext + '_url']}\t{r[ext + '_bytes']}\t{r[ext + '_md5']}")
if len({r["product_id"] for r in rows}) != len(rows):
    raise SystemExit("duplicate product")
print(f"source_plan=ok products={len(rows)} bytes={total}", file=sys.stderr)
PY

fetch_one() {
  local name="$1" url="$2" size="$3" md5="$4"
  local target="$DOWNLOAD_DIR/$name"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]] && [[ "$(md5sum "$target" | cut -d' ' -f1)" == "$md5" ]]; then
    return 0
  fi
  rm -f "$target"
  local attempt
  for attempt in 1 2 3; do
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -ge "$size" ]]; then
      if [[ "$(stat -c %s "$target.part")" != "$size" || "$(md5sum "$target.part" | cut -d' ' -f1)" != "$md5" ]]; then
        rm -f "$target.part"
      fi
    fi
    if [[ ! -f "$target.part" || "$(stat -c %s "$target.part")" -lt "$size" ]]; then
      curl -fL -sS -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
        --max-filesize 1000000 -o "$target.part" "$url" || true
    fi
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" == "$size" ]]; then
      if [[ "$(md5sum "$target.part" | cut -d' ' -f1)" == "$md5" ]]; then
        mv "$target.part" "$target"
        return 0
      fi
      echo "md5_mismatch attempt=$attempt $name" >&2
      rm -f "$target.part"
    elif [[ -f "$target.part" ]] && head -c 64 "$target.part" | grep -qi '<html\|<!doctype'; then
      echo "html_error_page attempt=$attempt $name" >&2
      rm -f "$target.part"
    fi
  done
  echo "FAILED $name" >&2
  return 1
}
export -f fetch_one
export DOWNLOAD_DIR

xargs -P "$PARALLEL" -L 1 bash -c 'fetch_one "$@"' _ < "$FETCH_LIST"
echo "files_present=$(find "$DOWNLOAD_DIR" -maxdepth 1 -type f \( -name '*.dat' -o -name '*.lbl' \) | wc -l)"

# Semantic validation of every pair (label keywords, layout, size, MD5).
python3 -I "$RECIPE_DIR/scripts/eea.py" check --sources "$SOURCES" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done candidate=$CANDIDATE_ID"
