#!/usr/bin/env bash
# Download the two AEMO GBB GasBBPipelineConnectionFlow bulk zips
# (gas days 2018-09-29 .. 2023-09-28 and 2023-09-29 .. present) from
# nemweb.com.au/Reports/CURRENT/GBB/ (~28.2 MB together on 2026-12-24).
#
# AEMO republishes both files in place (2023_2028 daily, as late revisions
# arrive), so no fixed checksum can be pinned. The recipe pins the content by
# a GasDate cutoff (2026-11-30, applied in build.sh); this script records the
# size, SHA-256 and Last-Modified actually fetched in
# downloads/<id>/fetch_provenance_<kind>.json and SHA256SUMS.
#
# Each zip is fully validated (scripts/validate_zip.py) before it is kept.
# Resumable: curl -C - on a .part file; a .part whose upstream size or
# Last-Modified changed since it was started is discarded first.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="aemo_gbb_pipeline_connection_point_daily_flow_gj_u32"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
BASE="https://nemweb.com.au/Reports/CURRENT/GBB"
UA="openzl-public-datasets-aemo-gbb/1.0"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

remote_meta() { # url -> "<total_size> <last-modified>"
  curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
    --user-agent "$UA" --output /dev/null --dump-header - "$1" | tr -d '\r' | awk '
      tolower($0) ~ /^content-range:/ { n = split($0, a, "/"); size = a[n] }
      tolower($0) ~ /^last-modified:/ { sub(/^[^:]*: */, ""); lm = $0 }
      END { gsub(/ /, "_", lm); print size, lm }'
}

failed=0
for kind in 2018_2023 2023_2028; do
  name="GasBBPipelineConnectionFlow_${kind}.zip"
  member="GasBBPipelineConnectionFlow_${kind}.CSV"
  url="$BASE/$name"
  dest="$DOWNLOAD_DIR/$name"
  prov="$DOWNLOAD_DIR/fetch_provenance_${kind}.json"
  if [ -f "$dest" ] && [ -f "$prov" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit $name (validated earlier; FORCE_DOWNLOAD=1 refetches)"
    continue
  fi
  read -r rsize rlm < <(remote_meta "$url")
  case "$rsize" in ''|*[!0-9]*) echo "FATAL: no Content-Range total for $url" >&2; exit 1 ;; esac
  if [ "$rsize" -lt 5000000 ]; then
    echo "FATAL: $url is only $rsize bytes (expected > 5 MB)" >&2; exit 1
  fi
  echo "remote $name size=$rsize last_modified=$rlm"
  if [ -f "$dest.part" ]; then
    if [ "$(cat "$dest.part.meta" 2>/dev/null || true)" != "$rsize $rlm" ]; then
      echo "discarding stale partial $dest.part (upstream changed)"
      rm -f "$dest.part"
    fi
  fi
  echo "$rsize $rlm" > "$dest.part.meta"
  [ -f "$dest.part" ] && [ "$(stat -c %s "$dest.part")" = "$rsize" ] || curl --fail --location --silent --show-error -C - --retry 10 --retry-delay 5 \
    --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
    --output "$dest.part" "$url"
  got="$(stat -c %s "$dest.part")"
  if [ "$got" != "$rsize" ]; then
    echo "ERROR: $name fetched $got bytes, upstream announced $rsize (republished mid-transfer?); rerun" >&2
    rm -f "$dest.part" "$dest.part.meta"
    failed=1
    continue
  fi
  if python3 -I "$RECIPE_DIR/scripts/validate_zip.py" "$dest.part" "$member" "$kind" "$prov.part" "$url"; then
    python3 -I - "$prov.part" "$rlm" <<'EOF'
import json, sys
p = sys.argv[1]
d = json.load(open(p))
d["last_modified_header"] = sys.argv[2].replace("_", " ")
json.dump(d, open(p, "w"), indent=2, sort_keys=True)
open(p, "a").write("\n")
EOF
    mv "$dest.part" "$dest"
    mv "$prov.part" "$prov"
    rm -f "$dest.part.meta"
  else
    echo "ERROR: $name failed semantic validation (kept as .invalid)" >&2
    mv "$dest.part" "$dest.invalid"
    rm -f "$prov.part" "$dest.part.meta"
    failed=1
  fi
done

if [ "$failed" != "0" ]; then
  echo "FATAL: at least one bulk file failed; see messages above" >&2
  exit 1
fi
( cd "$DOWNLOAD_DIR" && sha256sum GasBBPipelineConnectionFlow_2018_2023.zip GasBBPipelineConnectionFlow_2023_2028.zip > SHA256SUMS )
cat "$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
