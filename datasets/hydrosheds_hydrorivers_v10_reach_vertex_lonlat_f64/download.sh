#!/usr/bin/env bash
# Download the nine pinned HydroRIVERS v1.0 regional shapefile zips
# (af ar as au eu gr na sa si; never the global zip, which duplicates them)
# plus the HydroSHEDS v1.4 Technical Documentation (license agreement,
# Appendix A) from data.hydrosheds.org (Backblaze B2).
# Each file: resumable curl into a .part file (stall-based abort, no
# --max-time), then exact size, Backblaze SHA-1 (x-bz-content-sha1; the af
# object was uploaded as a large file and has none), SHA-256 when pinned in
# scripts/pins.json, and for the zips a content check
# (scripts/hydrorivers.py check-zip: exact member list with pinned method,
# sizes and CRC32, full CRC test of every member, WGS84 .prj, shp header file
# code 9994 / version 1000 / shape type 3 (PolyLine) / length = member size,
# and .shx record count = .dbf record count). Only then is it renamed into
# place. SHA-256 of every accepted file goes to download_plan.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hydrosheds_hydrorivers_v10_reach_vertex_lonlat_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/hydrorivers.py"
PINS_JSON="$RECIPE_DIR/scripts/pins.json"
UA="openzl-public-datasets-hydrorivers-download/1.0"
EXPECTED_BYTES=555600040

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# kind name url size sha1 sha256 ("-" = not pinned)
PLAN="$(python3 -I - "$PINS_JSON" <<'PY'
import json, sys
p = json.load(open(sys.argv[1]))
for r, v in p["regions"].items():
    print("zip", r, p["base_url"] + v["zip"], v["size_bytes"], v["b2_sha1"] or "-", v["sha256"] or "-")
t = p["techdoc"]
print("doc", "techdoc", t["url"], t["size_bytes"], t["b2_sha1"] or "-", t["sha256"] or "-")
PY
)"

first_url="$(awk 'NR==1{print $3}' <<< "$PLAN")"
code="$(curl --silent --show-error --location --range 0-0 --max-time 60 \
  --retry 5 --retry-delay 5 --user-agent "$UA" --output /dev/null --write-out '%{http_code}' "$first_url")"
[[ "$code" = "206" || "$code" = "200" ]] || { echo "liveness check failed http=$code url=$first_url" >&2; exit 1; }
echo "liveness ok http=$code"

validate() {  # kind name path size sha1 sha256
  local kind="$1" name="$2" path="$3" size="$4" sha1="$5" sha256="$6"
  [[ -f "$path" ]] || return 1
  [[ "$(stat -c %s "$path")" = "$size" ]] || { echo "size mismatch $name got=$(stat -c %s "$path") want=$size" >&2; return 1; }
  if [[ "$sha1" != "-" ]]; then
    [[ "$(sha1sum "$path" | awk '{print $1}')" = "$sha1" ]] || { echo "sha1 mismatch $name" >&2; return 1; }
  fi
  if [[ "$sha256" != "-" ]]; then
    [[ "$(sha256sum "$path" | awk '{print $1}')" = "$sha256" ]] || { echo "sha256 mismatch $name" >&2; return 1; }
  fi
  if [[ "$kind" = "zip" ]]; then
    python3 -I "$TOOL" check-zip "$path" "$name" || { echo "zip content check failed $name" >&2; return 1; }
  else
    [[ "$(head -c 5 "$path")" = "%PDF-" ]] || { echo "$name is not a PDF" >&2; return 1; }
  fi
  return 0
}

plan_out="$DOWNLOAD_DIR/download_plan.tsv"
printf 'name\tfilename\tsize_bytes\tsha1\tsha256\turl\n' > "$plan_out.tmp"
total=0
while read -r kind name url size sha1 sha256pin; do
  [[ -n "$kind" ]] || continue
  fname="${url##*/}"
  target="$DOWNLOAD_DIR/$fname"
  if validate "$kind" "$name" "$target" "$size" "$sha1" "$sha256pin" >/dev/null 2>&1; then
    echo "$name already present and valid"
  else
    rm -f "$target"
    part="$target.part"
    ok=0
    for attempt in 1 2 3 4 5; do
      if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then rm -f "$part"; fi
      if [[ ! -f "$part" ]] || (( $(stat -c %s "$part") < size )); then
        curl --fail --silent --show-error --location -C - \
          --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 --max-filesize $((size + 1024)) \
          --user-agent "$UA" --output "$part" "$url" \
          || { echo "curl failed $name attempt=$attempt" >&2; sleep 5; continue; }
      fi
      if validate "$kind" "$name" "$part" "$size" "$sha1" "$sha256pin"; then
        mv "$part" "$target"
        ok=1
        break
      fi
      echo "invalid payload $name attempt=$attempt; discarding partial file" >&2
      rm -f "$part"
    done
    (( ok == 1 )) || { echo "giving up on $name" >&2; exit 1; }
    echo "$name fetched bytes=$size"
  fi
  sha256="$(sha256sum "$target" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$name" "$fname" "$size" "$sha1" "$sha256" "$url" >> "$plan_out.tmp"
  total=$((total + size))
done <<< "$PLAN"

[[ "$total" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $total (want $EXPECTED_BYTES)" >&2; exit 1; }
stray="$(find "$DOWNLOAD_DIR" -maxdepth 1 -type f ! -name 'HydroRIVERS_v10_*_shp.zip' ! -name 'HydroSHEDS_TechDoc_v1_4.pdf' ! -name 'download_plan.tsv*' | wc -l)"
[[ "$stray" = "0" ]] || { echo "unexpected extra files in $DOWNLOAD_DIR" >&2; exit 1; }
mv "$plan_out.tmp" "$plan_out"
cat "$plan_out"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=10 bytes=$total"
