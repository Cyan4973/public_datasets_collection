#!/usr/bin/env bash
# Fetch, for each of the 156 pinned OpenTopography CA21_Salt / CA21_Ferrum
# sUAS SfM (Agisoft Metashape) LAZ tiles listed in sources.tsv:
#   prefixes/<tile>  bytes 0 .. prefix_bytes-1 of the LAZ file (header, VLRs,
#                    chunk table pointer, first min(10, n_chunks) LASzip chunks
#                    = up to 500,000 points; the whole point region of small tiles)
#   tails/<tile>     bytes table_offset .. end (the LASzip chunk table)
# plus the two DataCite records that carry the CC0 1.0 rights statements.
# HTTP Range GETs only (206 required); prefixes resume from the bytes already
# on disk. Every tile is validated (scripts/check_payload.py); the bucket's
# MinIO ETags are placeholders, so prefix SHA-256s go to download_plan.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="opentopography_ca21_saltferrum_sfm_point_normal_i8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-opentopography-ca21-saltferrum/1.0"
EXPECTED_TILES=156
EXPECTED_PREFIX_BYTES=798023471
EXPECTED_TAIL_BYTES=168360

mkdir -p "$DOWNLOAD_DIR/prefixes" "$DOWNLOAD_DIR/tails" "$LOG_DIR"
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
    if (( have == need )); then mv "$part" "$target"; return 0; fi
    echo "retry $attempt for $(basename "$target"): http=$code have=$have need=$need" >&2
    sleep 5
  done
  echo "giving up on $url" >&2
  return 1
}

# DataCite records (rights statements): small and dynamic, re-fetched each run
# and checked semantically.
for spec in "G9TX3CK0|Salt Creek" "G93F4MT2|Ferrum"; do
  doi="${spec%%|*}"
  want="${spec#*|}"
  dc="$DOWNLOAD_DIR/datacite_10.5069_$doi.json"
  rm -f "$dc"
  curl --globoff --fail --silent --show-error --location --retry 10 --retry-delay 5 \
    --retry-all-errors --connect-timeout 60 --user-agent "$UA" --output "$dc" \
    "https://api.datacite.org/dois/10.5069/$doi"
  python3 -I - "$dc" "$want" <<'EOF'
import json, sys
a = json.load(open(sys.argv[1], encoding="utf-8"))["data"]["attributes"]
rights = [r.get("rightsIdentifier", "").lower() for r in a.get("rightsList", [])]
title = a["titles"][0]["title"]
if rights != ["cc0-1.0"]:
    raise SystemExit(f"DataCite rights not CC0 1.0: {a.get('rightsList')}")
if sys.argv[2] not in title or "sSAF" not in title:
    raise SystemExit(f"unexpected DataCite title {title!r}")
print(f"datacite ok doi={a['doi']} title={title!r} rights={rights}")
EOF
done

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'tile\tprefix_file\tprefix_bytes\ttail_file\ttail_bytes\tsource_size_bytes\tlast_modified\tprefix_sha256\turl\n' > "$plan.tmp"
count=0
pbytes=0
tbytes=0
while IFS=$'\t' read -r tile _campaign _key size lm url _pc _otp table_offset _nch _pch _ppts prefix_bytes _hsha tail_bytes _rest; do
  [[ "$tile" != "tile" ]] || continue
  pre="$DOWNLOAD_DIR/prefixes/$tile"
  tl="$DOWNLOAD_DIR/tails/$tile"
  if [[ -s "$pre" && "$(stat -c %s "$pre")" = "$prefix_bytes" ]]; then
    echo "cache_hit prefix $tile bytes=$prefix_bytes"
  else
    rm -f "$pre"
    echo "fetch prefix $tile bytes=$prefix_bytes"
    fetch_range "$url" 0 "$((prefix_bytes - 1))" "$pre"
  fi
  if [[ ! -s "$tl" || "$(stat -c %s "$tl")" != "$tail_bytes" ]]; then
    rm -f "$tl" "$tl.part"
    fetch_range "$url" "$table_offset" "$((size - 1))" "$tl"
  fi
  if ! sha="$(python3 -I "$RECIPE_DIR/scripts/check_payload.py" "$RECIPE_DIR/sources.tsv" \
      "$tile" "$pre" "$tl" "$REPO_ROOT/tools/laz")"; then
    echo "invalid payload $tile; moved aside so a re-run refetches" >&2
    mv "$pre" "$pre.invalid"
    mv "$tl" "$tl.invalid"
    exit 1
  fi
  echo "ok $tile prefix_bytes=$prefix_bytes tail_bytes=$tail_bytes sha256=$sha"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$tile" "prefixes/$tile" "$prefix_bytes" \
    "tails/$tile" "$tail_bytes" "$size" "$lm" "$sha" "$url" >> "$plan.tmp"
  count=$((count + 1))
  pbytes=$((pbytes + prefix_bytes))
  tbytes=$((tbytes + tail_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = "$EXPECTED_TILES" ]] || { echo "unexpected tile count $count" >&2; exit 1; }
[[ "$pbytes" = "$EXPECTED_PREFIX_BYTES" ]] || { echo "unexpected prefix bytes $pbytes" >&2; exit 1; }
[[ "$tbytes" = "$EXPECTED_TAIL_BYTES" ]] || { echo "unexpected tail bytes $tbytes" >&2; exit 1; }
mv "$plan.tmp" "$plan"
echo "[$(date -Is)] download done dataset=$DATASET_ID tiles=$count prefix_bytes=$pbytes tail_bytes=$tbytes"
