#!/usr/bin/env bash
# Fetch the pinned SimulaMet Jammertest 2025 GSV table (constellation.csv) and
# the dataset card that carries the CC BY 4.0 grant, both at a fixed commit.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_simulamet_jammertest25_gsv_cn0_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

REPO="SimulaMet/gnss-nmea-jammertest25"
COMMIT="5d85e0416cb661c27dd931ea84f094a8dcb6b6f4"
UA="openzl-public-datasets/1.0"

CSV_URL="https://huggingface.co/datasets/$REPO/resolve/$COMMIT/constellation.csv"
CSV_SIZE=111329822
CSV_SHA256="bbcdc275f7ef610e00d93f9c688f68c3d81199164a208d9b89af4e8349781435"
README_URL="https://huggingface.co/datasets/$REPO/raw/$COMMIT/README.md"
README_SIZE=2909
README_SHA256="e396345751a990d8427419aa11425617292a9ec2ef00ef7f0e3e1941fe1a57eb"

identity_ok() {
  local path="$1" size="$2" sha="$3"
  [[ -f "$path" ]] && [[ "$(stat -c %s "$path")" == "$size" ]] && \
    [[ "$(sha256sum "$path" | awk '{print $1}')" == "$sha" ]]
}

fetch_big() {
  # Resumable, stall-bounded transfer into a .part file; no hard --max-time.
  local url="$1" output="$2" size="$3" sha="$4"
  if identity_ok "$output" "$size" "$sha" && [[ "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    echo "reuse file=$(basename "$output") bytes=$size"
    return
  fi
  local part="$output.part"
  if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then
    rm -f "$part"
  fi
  local attempt
  for attempt in 1 2 3 4 5; do
    if [[ -f "$part" ]] && [[ "$(stat -c %s "$part")" == "$size" ]]; then
      break
    fi
    if curl --globoff -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --max-filesize 200000000 --user-agent "$UA" \
        --output "$part" "$url"; then
      break
    fi
    echo "curl attempt $attempt failed; resuming" >&2
    sleep 10
  done
  if [[ ! -f "$part" ]] || [[ "$(stat -c %s "$part")" != "$size" ]]; then
    echo "FATAL: size mismatch for $(basename "$output"): got $(stat -c %s "$part" 2>/dev/null || echo none), want $size" >&2
    exit 1
  fi
  if [[ "$(sha256sum "$part" | awk '{print $1}')" != "$sha" ]]; then
    echo "FATAL: sha256 mismatch for $(basename "$output"); removing partial file" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$output"
  echo "fetched file=$(basename "$output") bytes=$size sha256=$sha"
}

fetch_small() {
  local url="$1" output="$2" size="$3" sha="$4"
  if identity_ok "$output" "$size" "$sha" && [[ "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    echo "reuse file=$(basename "$output") bytes=$size"
    return
  fi
  curl --globoff -fsSL --retry 10 --retry-delay 10 --retry-all-errors --connect-timeout 30 \
    --max-time 300 --max-filesize 1000000 --user-agent "$UA" --output "$output.part" "$url"
  if ! identity_ok "$output.part" "$size" "$sha"; then
    echo "FATAL: identity mismatch for $(basename "$output")" >&2
    exit 1
  fi
  mv "$output.part" "$output"
  echo "fetched file=$(basename "$output") bytes=$size sha256=$sha"
}

fetch_small "$README_URL" "$DOWNLOAD_DIR/README.md" "$README_SIZE" "$README_SHA256"
fetch_big "$CSV_URL" "$DOWNLOAD_DIR/constellation.csv" "$CSV_SIZE" "$CSV_SHA256"

# Best-effort snapshot of the Hub API record (rate-limited for anonymous
# clients; the pinned README front matter is the required license evidence).
if curl --globoff -fsSL --retry 3 --retry-delay 30 --connect-timeout 30 --max-time 120 \
    --max-filesize 1000000 --user-agent "$UA" --output "$DOWNLOAD_DIR/hub_api.json.part" \
    "https://huggingface.co/api/datasets/$REPO"; then
  mv "$DOWNLOAD_DIR/hub_api.json.part" "$DOWNLOAD_DIR/hub_api.json"
else
  rm -f "$DOWNLOAD_DIR/hub_api.json.part"
  echo "warning: Hub API snapshot unavailable (anonymous rate limit); continuing with pinned README evidence"
fi

export DOWNLOAD_DIR
python3 -I - <<'PY'
import csv
import json
import os
from pathlib import Path

root = Path(os.environ["DOWNLOAD_DIR"])
readme = (root / "README.md").read_text(encoding="utf-8")
front = readme.split("---", 2)
if len(front) < 3 or "license: cc-by-4.0" not in front[1]:
    raise SystemExit("README front matter no longer declares license: cc-by-4.0")
api = root / "hub_api.json"
if api.is_file():
    record = json.loads(api.read_text(encoding="utf-8"))
    license_value = (record.get("cardData") or {}).get("license")
    if license_value not in (None, "cc-by-4.0") or record.get("private") or record.get("gated"):
        raise SystemExit(f"Hub API record changed: license={license_value} private={record.get('private')} gated={record.get('gated')}")
    print(f"hub api: sha={record.get('sha')} license={license_value} gated={record.get('gated')}")
expected_header = ["ts", "node_id", "module_id", "prn", "elevation", "azimuth", "snr", "system"]
with (root / "constellation.csv").open("r", encoding="utf-8", newline="") as handle:
    reader = csv.reader(handle)
    header = next(reader)
    if header != expected_header:
        raise SystemExit(f"constellation.csv header changed: {header}")
    first = next(reader)
    if len(first) != 8 or len(first[0]) != 23:
        raise SystemExit(f"unexpected first row: {first}")
print("payload checks ok: CC BY 4.0 front matter, GSV header", ",".join(expected_header))
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
