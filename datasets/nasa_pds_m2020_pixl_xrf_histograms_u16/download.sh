#!/usr/bin/env bash
# Fetch the 30 pinned Mars 2020 PIXL ENA products (CSV + PDS4 XML label) listed
# in sources.tsv (352,998,604 bytes) and validate each pair against its pinned
# size, the bundle MD5 manifest value, and its label (detector-A normal
# histogram table, 4096 x ASCII_Integer HISTOGRAM channels, header offset,
# record count, field counts). The host answers bad names with an HTTP 200
# HTML page, so transport success alone is never trusted.
# Resumable: re-runs keep validated files and resume partial .part files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_m2020_pixl_xrf_histograms_u16"
SOURCES="$RECIPE_DIR/sources.tsv"
DOWNLOAD_DIR="$DATA_DIR/downloads/$CANDIDATE_ID"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
PARALLEL="${DOWNLOAD_PARALLEL:-4}"
EXPECTED_PRODUCTS=30
EXPECTED_BYTES=352998604
EXPECTED_SOURCES_SHA256="d97d0478aacf8d86d60f5b21755b5386d2605e0b151f495ea4e5f667d3e6984a"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start candidate=$CANDIDATE_ID"

actual_sha="$(sha256sum "$SOURCES" | cut -d' ' -f1)"
[[ "$actual_sha" == "$EXPECTED_SOURCES_SHA256" ]] || { echo "sources.tsv SHA-256 changed: $actual_sha" >&2; exit 1; }

# Validate the source plan before any network I/O.
python3 -I - "$SOURCES" "$EXPECTED_PRODUCTS" "$EXPECTED_BYTES" <<'PY'
import csv, re, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8", newline=""), delimiter="\t"))
if len(rows) != int(sys.argv[2]) or [int(r["ordinal"]) for r in rows] != list(range(1, len(rows) + 1)):
    raise SystemExit("pinned product count or order changed")
total = sum(int(r["csv_bytes"]) + int(r["xml_bytes"]) for r in rows)
if total != int(sys.argv[3]):
    raise SystemExit(f"pinned byte total changed: {total}")
prefix = "https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_pixl/data_raw_spectroscopy/sol_"
name_re = re.compile(r"PS__(\d{4})_\d{10}_\d{3}ENA__\d{20}___[A-Z]\d{2}\.CSV")
for r in rows:
    name = r["csv_filename"]
    m = name_re.fullmatch(name)
    if not m or int(m.group(1)) != int(r["sol"]) or r["xml_filename"] != name[:-4] + ".xml":
        raise SystemExit(f"unsafe or inconsistent product name {name}")
    sol = f"{int(r['sol']):05d}"
    if r["csv_url"] != f"{prefix}{sol}/{name}" or r["xml_url"] != f"{prefix}{sol}/{r['xml_filename']}":
        raise SystemExit(f"non-official or inconsistent URL for {name}")
    for k in ("csv_md5", "xml_md5"):
        if not re.fullmatch(r"[0-9a-f]{32}", r[k]):
            raise SystemExit(f"bad pinned {k} for {name}")
if len({r["csv_filename"] for r in rows}) != len(rows):
    raise SystemExit("duplicate product")
print(f"source_plan=ok products={len(rows)} bytes={total}")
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
        --max-filesize 40000000 -o "$target.part" "$url" || true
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

# One line per file: name, url, size, md5 (CSV and XML of each product).
tail -n +2 "$SOURCES" | awk -F'\t' '{print $3 "\t" $4 "\t" $5 "\t" $6; print $7 "\t" $8 "\t" $9 "\t" $10}' \
  | xargs -P "$PARALLEL" -L 1 bash -c 'fetch_one "$@"' _

# Semantic validation of every pair and a durable inventory.
python3 -I "$RECIPE_DIR/scripts/pixl.py" check --sources "$SOURCES" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done candidate=$CANDIDATE_ID"
