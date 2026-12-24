#!/usr/bin/env bash
# Fetch, for each of the 20 pinned ERDAS IMAGINE (Leica Photogrammetry Suite)
# satellite-stereo point clouds listed in sources.tsv (OpenTopography
# Community DataSpace, 'Point clouds derived from satellite imagery'):
#   prefixes/<file>  bytes 0 .. prefix_bytes-1 of the LAZ file (header, VLRs,
#                    chunk table pointer, first 40 LASzip chunks = 2,000,000 points)
#   tails/<file>     bytes table_offset .. table_offset+tail_bytes-1 (the LASzip
#                    chunk table alone)
# plus the six DataCite records (one per source dataset) that carry the CC BY 4.0 rights statements.
# HTTP Range GETs only (206 required, a 200 full-file answer is refused);
# prefixes resume from the bytes already on disk. Every file is validated by
# scripts/check_payload.py; the bucket's MinIO ETags are placeholders, so
# prefix SHA-256s are recorded in download_plan.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="opentopography_satellite_stereo_erdas_lps_laz_x_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-opentopography-satstereo/1.0"
EXPECTED_FILES=20
EXPECTED_PREFIX_BYTES=228334707
EXPECTED_TAIL_BYTES=116241
DOIS=(G9SJ1HSG G9J101D1 G98G8HXK G9H13076 G93R0R3W G9NS0S3M)

mkdir -p "$DOWNLOAD_DIR/prefixes" "$DOWNLOAD_DIR/tails" "$DOWNLOAD_DIR/datacite" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# fetch_range URL START END TARGET: bytes START..END (inclusive) into TARGET,
# resuming from TARGET.part. Each attempt asks for the missing remainder and
# appends what arrived; a non-206 answer (server ignoring Range) aborts.
fetch_range() {
  local url="$1" start="$2" end="$3" target="$4"
  local need=$((end - start + 1)) part="$target.part" have code attempt
  for attempt in $(seq 1 20); do
    have=0
    [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    if (( have > need )); then rm -f "$part"; have=0; fi
    if (( have == need )); then mv "$part" "$target"; return 0; fi
    rm -f "$part.seg"
    code="$(curl --globoff --silent --show-error --location \
      --range "$((start + have))-$end" --max-filesize "$((need - have + 4096))" \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --write-out '%{http_code}' --output "$part.seg" "$url" || true)"
    if [[ "$code" = "206" && -f "$part.seg" ]]; then
      cat "$part.seg" >> "$part"
    elif [[ "$code" = "200" ]]; then
      echo "server ignored the Range header for $url; refusing a full download" >&2
      rm -f "$part.seg"
      return 1
    fi
    rm -f "$part.seg"
    have="$(stat -c %s "$part" 2>/dev/null || echo 0)"
    if (( have > need )); then rm -f "$part"; have=0; fi
    if (( have == need )); then mv "$part" "$target"; return 0; fi
    echo "retry $attempt for $(basename "$target"): http=$code have=$have need=$need" >&2
    sleep 5
  done
  echo "giving up on $url" >&2
  return 1
}

# DataCite records (rights statements): small and dynamic, re-fetched each run
# and checked semantically.
for doi in "${DOIS[@]}"; do
  dc="$DOWNLOAD_DIR/datacite/10.5069_$doi.json"
  rm -f "$dc"
  curl --globoff --fail --silent --show-error --location --retry 10 --retry-delay 5 \
    --retry-all-errors --connect-timeout 60 --user-agent "$UA" --output "$dc" \
    "https://api.datacite.org/dois/10.5069/$doi"
  python3 -I -B - "$dc" <<'EOF'
import json, sys
a = json.load(open(sys.argv[1], encoding="utf-8"))["data"]["attributes"]
rights = [r.get("rightsIdentifier", "").lower() for r in a.get("rightsList", [])]
title = a["titles"][0]["title"]
if "cc-by-4.0" not in rights:
    raise SystemExit(f"DataCite rights not CC BY 4.0: {a.get('rightsList')}")
if not title.startswith("Point clouds derived from satellite imagery"):
    raise SystemExit(f"unexpected DataCite title {title!r}")
print(f"datacite ok doi={a['doi']} title={title!r} rights={rights}")
EOF
done

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'file\tprefix_file\tprefix_bytes\ttail_file\ttail_bytes\tsource_size_bytes\tlast_modified\tprefix_sha256\turl\n' > "$plan.tmp"
count=0
pbytes=0
tbytes=0
while IFS=$'\t' read -r name _key _doi size lm url _sw _ver _pf _rl _comp _pc _xs _xo _xmin _xmax _otp table_offset prefix_bytes _hsha tail_bytes _tsha _cb; do
  [[ "$name" != "file" ]] || continue
  pre="$DOWNLOAD_DIR/prefixes/$name"
  tl="$DOWNLOAD_DIR/tails/$name"
  if [[ -s "$pre" && "$(stat -c %s "$pre")" = "$prefix_bytes" ]]; then
    echo "cache_hit prefix $name bytes=$prefix_bytes"
  else
    rm -f "$pre"
    echo "fetch prefix $name bytes=$prefix_bytes"
    fetch_range "$url" 0 "$((prefix_bytes - 1))" "$pre"
  fi
  if [[ ! -s "$tl" || "$(stat -c %s "$tl")" != "$tail_bytes" ]]; then
    rm -f "$tl" "$tl.part"
    fetch_range "$url" "$table_offset" "$((table_offset + tail_bytes - 1))" "$tl"
  fi
  if ! sha="$(python3 -I -B "$RECIPE_DIR/scripts/check_payload.py" "$RECIPE_DIR/sources.tsv" \
      "$name" "$pre" "$tl" "$REPO_ROOT/tools/laz")"; then
    echo "invalid payload $name; moved aside so a re-run refetches" >&2
    mv "$pre" "$pre.invalid"
    mv "$tl" "$tl.invalid"
    exit 1
  fi
  echo "ok $name prefix_bytes=$prefix_bytes tail_bytes=$tail_bytes sha256=$sha"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$name" "prefixes/$name" "$prefix_bytes" \
    "tails/$name" "$tail_bytes" "$size" "$lm" "$sha" "$url" >> "$plan.tmp"
  count=$((count + 1))
  pbytes=$((pbytes + prefix_bytes))
  tbytes=$((tbytes + tail_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $count" >&2; exit 1; }
[[ "$pbytes" = "$EXPECTED_PREFIX_BYTES" ]] || { echo "unexpected prefix bytes $pbytes" >&2; exit 1; }
[[ "$tbytes" = "$EXPECTED_TAIL_BYTES" ]] || { echo "unexpected tail bytes $tbytes" >&2; exit 1; }
mv "$plan.tmp" "$plan"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count prefix_bytes=$pbytes tail_bytes=$tbytes"
