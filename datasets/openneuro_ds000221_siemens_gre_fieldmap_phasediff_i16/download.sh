#!/usr/bin/env bash
# Fetch the 618 pinned ds000221 acq-GEfmap phasediff NIfTI volumes and their
# BIDS sidecars from the public OpenNeuro S3 bucket, validate each against the
# pinned size and MD5 (S3 single-part ETag), then validate every volume's
# NIfTI-1 header and every sidecar semantically.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
CANDIDATE_ID="openneuro_ds000221_siemens_gre_fieldmap_phasediff_i16"
DOWNLOAD_DIR="$DATA_DIR/downloads/$CANDIDATE_ID"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
BASE_URL="https://s3.amazonaws.com/openneuro.org"
UA="openzl-public-datasets-openneuro-fmap/1.0"

mkdir -p "$DOWNLOAD_DIR/volumes" "$DOWNLOAD_DIR/sidecars" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start candidate=$CANDIDATE_ID"

# License evidence: the BIDS dataset_description.json must declare CC0.
DESC="$DOWNLOAD_DIR/dataset_description.json"
curl -fsS -L --retry 5 --retry-all-errors --retry-delay 3 --max-time 120 \
  --max-filesize 1000000 --user-agent "$UA" \
  -o "$DESC.part" "$BASE_URL/ds000221/dataset_description.json"
mv "$DESC.part" "$DESC"
python3 - "$DESC" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
if d.get("License") != "CC0":
    raise SystemExit(f"expected License=CC0, found {d.get('License')!r}")
if d.get("DatasetDOI") != "10.18112/openneuro.ds000221.v1.0.0":
    raise SystemExit(f"unexpected DatasetDOI {d.get('DatasetDOI')!r}")
if d.get("Name") != "MPI-Leipzig_Mind-Brain-Body":
    raise SystemExit(f"unexpected Name {d.get('Name')!r}")
print(f"license={d['License']} doi={d['DatasetDOI']}")
PY

valid() {  # path size md5
  [[ -f "$1" ]] && [[ "$(stat -c %s "$1")" == "$2" ]] \
    && [[ "$(md5sum "$1" | cut -d' ' -f1)" == "$3" ]]
}

fetch() {  # key target size md5
  local key="$1" target="$2" size="$3" md5="$4" attempt
  if valid "$target" "$size" "$md5"; then
    return 0
  fi
  rm -f "$target"
  for attempt in 1 2 3; do
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -gt "$size" ]]; then
      rm -f "$target.part"
    fi
    curl -fsS -L -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      -o "$target.part" "$BASE_URL/$key" || true
    if valid "$target.part" "$size" "$md5"; then
      mv "$target.part" "$target"
      return 0
    fi
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -ge "$size" ]]; then
      echo "size/md5 mismatch for $key (attempt $attempt); refetching from scratch"
      rm -f "$target.part"
    fi
    sleep 5
  done
  echo "FAILED to fetch a valid copy of $key" >&2
  return 1
}

n=0
vol_bytes=0
json_bytes=0
while IFS=$'\t' read -r key size md5 _subject _session _run json_key json_size json_md5 _lm; do
  [[ "$key" == "key" ]] && continue
  fetch "$key" "$DOWNLOAD_DIR/volumes/${key##*/}" "$size" "$md5"
  fetch "$json_key" "$DOWNLOAD_DIR/sidecars/${json_key##*/}" "$json_size" "$json_md5"
  n=$((n + 1))
  vol_bytes=$((vol_bytes + size))
  json_bytes=$((json_bytes + json_size))
  if (( n % 50 == 0 )); then
    echo "[$(date -Is)] fetched $n/618 volumes ($vol_bytes bytes)"
  fi
done < "$RECIPE_DIR/selection.tsv"

if [[ "$n" -ne 618 || "$vol_bytes" -ne 488210637 || "$json_bytes" -ne 460927 ]]; then
  echo "aggregate mismatch: files=$n volume_bytes=$vol_bytes sidecar_bytes=$json_bytes" >&2
  exit 1
fi
echo "pinned objects ok: files=$n volume_bytes=$vol_bytes sidecar_bytes=$json_bytes"

python3 "$RECIPE_DIR/scripts/phasediff.py" check-downloads \
  --recipe-dir "$RECIPE_DIR" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done candidate=$CANDIDATE_ID"
