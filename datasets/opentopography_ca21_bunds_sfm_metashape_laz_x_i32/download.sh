#!/usr/bin/env bash
# Fetch the 40 pinned OpenTopography CA21_Bunds (Southern San Andreas Fault
# sUAS SfM, Agisoft Metashape) LAZ tiles listed in sources.tsv, plus the
# DataCite record that carries the CC BY 4.0 rights statement. Resumable curl;
# every tile is validated for size, LAS 1.2 / compressed PDRF 2 / 29-byte
# records / scale 0.001 / Metashape, the pinned point count, X offset and
# X bounds; SHA-256s are recorded in download_plan.tsv (the bucket's MinIO
# ETags are all-zero placeholders, so no server digest exists).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="opentopography_ca21_bunds_sfm_metashape_laz_x_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TILE_DIR="$DOWNLOAD_DIR/tiles"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-opentopography-ca21/1.0"
DATACITE_URL="https://api.datacite.org/dois/10.5069/G94M92RG"
EXPECTED_TILES=40
EXPECTED_BYTES=624864998

mkdir -p "$TILE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch() {  # url target
  local url="$1" target="$2"
  curl --globoff --fail --silent --show-error --location -C - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$target.part" "$url"
  mv "$target.part" "$target"
}

# DataCite record (rights statement). Small and dynamic (citation counts), so
# it is re-fetched each run and checked semantically, not by checksum.
dc="$DOWNLOAD_DIR/datacite_10.5069_G94M92RG.json"
rm -f "$dc" "$dc.part"
fetch "$DATACITE_URL" "$dc"
python3 -I - "$dc" <<'EOF'
import json, sys
a = json.load(open(sys.argv[1], encoding="utf-8"))["data"]["attributes"]
rights = [r.get("rightsIdentifier", "").lower() for r in a.get("rightsList", [])]
title = a["titles"][0]["title"]
if "cc-by-4.0" not in rights:
    raise SystemExit(f"DataCite rights not CC BY 4.0: {a.get('rightsList')}")
if "San Andreas" not in title:
    raise SystemExit(f"unexpected DataCite title {title!r}")
print(f"datacite ok title={title!r} rights={rights}")
EOF

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'tile\tlocal_file\tsize_bytes\tlast_modified\tpoint_count\tx_offset\tsha256\turl\n' > "$plan.tmp"
count=0
bytes=0
while IFS=$'\t' read -r tile size last_modified url point_count x_offset x_min x_max; do
  [[ "$tile" != "tile" ]] || continue
  target="$TILE_DIR/$tile"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size" ]]; then
    echo "cache_hit $tile bytes=$size"
  else
    rm -f "$target"
    echo "fetch $tile bytes=$size"
    fetch "$url" "$target"
  fi
  if ! actual_sha="$(python3 -I "$RECIPE_DIR/scripts/check_payload.py" "$target" "$size" "$point_count" "$x_offset" "$x_min" "$x_max")"; then
    echo "invalid payload $tile; moved aside so a re-run refetches" >&2
    mv "$target" "$target.invalid"
    exit 1
  fi
  echo "ok $tile points=$point_count x_offset=$x_offset sha256=$actual_sha"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$tile" "tiles/$tile" "$size" "$last_modified" \
    "$point_count" "$x_offset" "$actual_sha" "$url" >> "$plan.tmp"
  count=$((count + 1))
  bytes=$((bytes + size))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = "$EXPECTED_TILES" ]] || { echo "unexpected tile count $count" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected tile bytes $bytes" >&2; exit 1; }
mv "$plan.tmp" "$plan"
echo "[$(date -Is)] download done dataset=$DATASET_ID tiles=$count bytes=$bytes"
