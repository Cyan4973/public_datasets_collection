#!/usr/bin/env bash
# Fetch the 153 pinned Mars 2020 SHERLOC ERA products (CSV + PDS4 label) listed
# in sources.tsv: 351,879,597 CSV bytes + 23,616,627 label bytes. Every file is
# checked against its pinned size and the bundle MD5 manifest value; then each
# label is parsed (ERA title, file_name, region tables) and each CSV is fully
# decoded against the label (2148 unsigned ints per record, 0..65535, record
# counts exact). The host answers bad names with an HTTP 200 HTML page, so
# transport success alone is never trusted. Resumable: re-runs keep validated
# files and resume partial .part files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_m2020_sherloc_raman_spectra_u16"
SOURCES="$RECIPE_DIR/sources.tsv"
DOWNLOAD_DIR="$DATA_DIR/downloads/$CANDIDATE_ID"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
PARALLEL="${DOWNLOAD_PARALLEL:-4}"
EXPECTED_PRODUCTS=153
EXPECTED_CSV_BYTES=351879597
EXPECTED_XML_BYTES=23616627
EXPECTED_SOURCES_SHA256="a0311d54249ec52f1f715db70d57718b2f069c0c95553fa1d4802be4bb262c6b"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start candidate=$CANDIDATE_ID"

actual_sha="$(sha256sum "$SOURCES" | cut -d' ' -f1)"
[[ "$actual_sha" == "$EXPECTED_SOURCES_SHA256" ]] || { echo "sources.tsv SHA-256 changed: $actual_sha" >&2; exit 1; }

# Validate the source plan before any network I/O.
python3 -I - "$SOURCES" "$EXPECTED_PRODUCTS" "$EXPECTED_CSV_BYTES" "$EXPECTED_XML_BYTES" <<'PY'
import csv, re, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8", newline=""), delimiter="\t"))
if len(rows) != int(sys.argv[2]) or [int(r["ordinal"]) for r in rows] != list(range(1, len(rows) + 1)):
    raise SystemExit("pinned product count or order changed")
if sum(int(r["csv_bytes"]) for r in rows) != int(sys.argv[3]) or sum(int(r["xml_bytes"]) for r in rows) != int(sys.argv[4]):
    raise SystemExit("pinned byte totals changed")
base = "https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_sherloc/data_raw/sol_"
for r in rows:
    p = r["product"]
    if not re.fullmatch(r"SS__\d{4}_\d{10}_\d{3}ERA__\w{17,40}_J\d\d", p) or int(p[4:8]) != int(r["sol"]):
        raise SystemExit(f"unsafe or inconsistent product name {p}")
    for kind, ext in (("csv", ".CSV"), ("xml", ".xml")):
        if r[f"{kind}_url"] != f"{base}{int(r['sol']):05d}/{p}{ext}":
            raise SystemExit(f"non-official or inconsistent URL for {p}{ext}")
        if not re.fullmatch(r"[0-9a-f]{32}", r[f"{kind}_md5"]):
            raise SystemExit(f"bad pinned MD5 for {p}{ext}")
    if int(r["csv_bytes"]) > 10_000_000 or int(r["xml_bytes"]) > 2_000_000:
        raise SystemExit(f"pinned size outside the selection cap for {p}")
if len({r["product"] for r in rows}) != len(rows) or len({r["sol"] for r in rows}) != len(rows):
    raise SystemExit("duplicate product or sol")
print(f"source_plan=ok products={len(rows)}")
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
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -ge "$size" ]]; then
      if [[ "$(stat -c %s "$target.part")" != "$size" || "$(md5sum "$target.part" | cut -d' ' -f1)" != "$md5" ]]; then
        rm -f "$target.part"
      fi
    fi
    if [[ ! -f "$target.part" || "$(stat -c %s "$target.part")" -lt "$size" ]]; then
      curl -fL -sS -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
        --max-filesize 12000000 -o "$target.part" "$url" || true
    fi
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" == "$size" ]]; then
      if [[ "$(md5sum "$target.part" | cut -d' ' -f1)" == "$md5" ]]; then
        mv "$target.part" "$target"
        echo "fetched $name"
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

# columns: 3 product, 4 csv_url, 5 csv_bytes, 6 csv_md5, 7 xml_url, 8 xml_bytes, 9 xml_md5
tail -n +2 "$SOURCES" \
  | awk -F'\t' '{print $3 ".CSV\t" $4 "\t" $5 "\t" $6; print $3 ".xml\t" $7 "\t" $8 "\t" $9}' \
  | xargs -P "$PARALLEL" -L 1 bash -c 'fetch_one "$@"' _

# Semantic validation of every payload (label structure, full CSV decode) and
# a durable inventory.
python3 -I "$RECIPE_DIR/scripts/sherloc.py" check --sources "$SOURCES" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done candidate=$CANDIDATE_ID"
