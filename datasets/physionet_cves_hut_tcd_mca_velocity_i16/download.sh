#!/usr/bin/env bash
# Fetch the head-up-tilt group of PhysioNet CVES 1.0.0 from the official
# anonymous S3 mirror: SHA256SUMS.txt, RECORDS, the conversion notebook, and
# the WFDB headers and interleaved .dat files (845,727,620 B) of the 36 records
# s0064-s0295 (one TCD output regime; s0305-s0402 are not fetched), plus the
# license evidence pages. Large .dat files are resumable (.part + curl -C -,
# stall-bounded, no --max-time); every file is checked against the pinned
# size and SHA-256 (small files) or size and S3 ETag (.dat), and every header
# and WFDB signal checksum is validated by scripts/cves_download_check.py.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1  # keep the recipe directory free of __pycache__

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="physionet_cves_hut_tcd_mca_velocity_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://physionet-open.s3.amazonaws.com/cves/1.0.0"
GROUP_URL="$BASE_URL/data/head-up-tilt"
LICENSE_PAGE_URL="https://physionet.org/content/cves/1.0.0/"
LICENSE_VIEW_URL="https://physionet.org/content/cves/view-license/1.0.0/"

mkdir -p "$DOWNLOAD_DIR/hea" "$DOWNLOAD_DIR/dat" "$DOWNLOAD_DIR/conversion" "$DOWNLOAD_DIR/license" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

file_size() { wc -c <"$1" | tr -d '[:space:]'; }
file_sha256() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | cut -d' ' -f1
  else
    shasum -a 256 "$1" | cut -d' ' -f1
  fi
}
file_etag() {
  python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import cves_pins as p; print(p.s3_etag(sys.argv[2]))' \
    "$RECIPE_DIR/scripts" "$1"
}

# Small pinned file: fetch whole, check size and SHA-256, then promote.
fetch_small() {
  local rel="$1" size="$2" sha="$3" url="$4"
  local target="$DOWNLOAD_DIR/$rel"
  if [[ -f "$target" && "$(file_size "$target")" == "$size" && "$(file_sha256 "$target")" == "$sha" ]]; then
    echo "cache_hit file=$rel"
    return 0
  fi
  rm -f "$target" "$target.part"
  echo "fetch file=$rel"
  curl -fsSL --retry 10 --retry-delay 5 --connect-timeout 30 --max-time 300 \
    --max-filesize 1000000 -o "$target.part" "$url"
  if [[ "$(file_size "$target.part")" != "$size" ]]; then
    echo "size mismatch for $rel: $(file_size "$target.part") != $size" >&2
    rm -f "$target.part"
    exit 1
  fi
  if [[ "$(file_sha256 "$target.part")" != "$sha" ]]; then
    echo "SHA-256 mismatch for $rel" >&2
    rm -f "$target.part"
    exit 1
  fi
  mv "$target.part" "$target"
}

# Large pinned file: resumable curl into .part, stall-bounded (no --max-time),
# promoted only when size and S3 ETag both match.
fetch_large() {
  local rel="$1" size="$2" etag="$3" url="$4"
  local target="$DOWNLOAD_DIR/$rel"
  local part="$target.part"
  if [[ -f "$target" ]]; then
    if [[ "$(file_size "$target")" == "$size" ]]; then
      echo "cache_hit file=$rel (ETag re-checked in final validation)"
      return 0
    fi
    echo "stale file=$rel size=$(file_size "$target") expected=$size; refetching"
    rm -f "$target"
  fi
  local attempt current
  for attempt in 1 2 3 4 5; do
    current=0
    [[ -f "$part" ]] && current="$(file_size "$part")"
    if (( current > size )); then
      echo "oversized partial file=$rel size=$current; restarting"
      rm -f "$part"
      current=0
    fi
    if (( current < size )); then
      echo "fetch file=$rel attempt=$attempt resume_from=$current expected=$size"
      if ! curl -fL -C - --retry 10 --retry-delay 5 --connect-timeout 30 \
          --speed-limit 1024 --speed-time 120 -sS -o "$part" "$url"; then
        echo "curl failed for $rel (attempt $attempt); will resume"
        sleep 5
        continue
      fi
      current="$(file_size "$part")"
    fi
    if (( current == size )); then
      if [[ "$(file_etag "$part")" == "$etag" ]]; then
        mv "$part" "$target"
        echo "ok file=$rel bytes=$size"
        return 0
      fi
      echo "S3 ETag mismatch for complete partial $rel; deleting and refetching"
      rm -f "$part"
    fi
  done
  echo "failed to fetch $rel after 5 attempts" >&2
  exit 1
}

# Liveness check: one-byte range GET on the first .dat.
curl -fsSL -r 0-0 --connect-timeout 30 --max-time 60 -o /dev/null "$GROUP_URL/s0064-head-up-tilt.dat" || {
  echo "source not reachable: $GROUP_URL" >&2
  exit 1
}

PINS_TSV="$(python3 - "$RECIPE_DIR/scripts" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import cves_pins as p
print(f"S\tSHA256SUMS.txt\t{p.SHA256SUMS_BYTES}\t{p.SHA256SUMS_SHA256}\tSHA256SUMS.txt")
print(f"S\tRECORDS\t{p.RECORDS_BYTES}\t{p.RECORDS_SHA256}\tRECORDS")
print(f"S\t{p.NOTEBOOK_NAME}\t{p.NOTEBOOK_BYTES}\t{p.NOTEBOOK_SHA256}\t{p.NOTEBOOK_NAME}")
for r in p.kept_record_rows():
    print(f"S\thea/{r['record_id']}.hea\t{r['hea_bytes']}\t{r['hea_sha256']}\t{p.GROUP_DIR}/{r['record_id']}.hea")
for r in p.kept_record_rows():
    print(f"L\tdat/{r['record_id']}.dat\t{r['dat_bytes']}\t{r['dat_etag']}\t{p.GROUP_DIR}/{r['record_id']}.dat")
PY
)"

# 3 release files + 36 headers + 36 .dat files.
[[ "$(grep -c . <<<"$PINS_TSV")" == "75" ]] || { echo "pin table must list 75 files" >&2; exit 1; }

# Remove any undeclared header or data file (e.g. s0305+ records fetched by an
# earlier version of this recipe), so the download directory holds only the
# declared resources.
for f in "$DOWNLOAD_DIR"/hea/* "$DOWNLOAD_DIR"/dat/*; do
  [[ -e "$f" ]] || continue
  rel="${f#"$DOWNLOAD_DIR"/}"
  rel_base="${rel%.part}"
  if ! cut -f2 <<<"$PINS_TSV" | grep -qxF "$rel_base"; then
    echo "remove undeclared file=$rel"
    rm -f "$f"
  fi
done

while IFS=$'\t' read -r -u 3 kind rel size check remote; do
  [[ "$rel" =~ ^(SHA256SUMS\.txt|RECORDS|conversion/convert-final\.ipynb|hea/s[0-9]{4}-head-up-tilt\.hea|dat/s[0-9]{4}-head-up-tilt\.dat)$ ]] || {
    echo "unsafe pinned file name: $rel" >&2
    exit 1
  }
  case "$kind" in
    L) fetch_large "$rel" "$size" "$check" "$BASE_URL/$remote" ;;
    S) fetch_small "$rel" "$size" "$check" "$BASE_URL/$remote" ;;
    *) echo "bad pin kind $kind" >&2; exit 1 ;;
  esac
done 3<<<"$PINS_TSV"

# License evidence (the release ships no LICENSE file). Site-rendered pages
# are not hash-pinned; each must carry the expected license statements.
fetch_evidence() {
  local name="$1" url="$2"
  shift 2
  local target="$DOWNLOAD_DIR/license/$name"
  echo "fetch license evidence file=license/$name url=$url"
  curl -fsSL --retry 10 --retry-delay 5 --connect-timeout 30 --max-time 300 \
    --max-filesize 5000000 -o "$target.part" "$url"
  local needle
  for needle in "$@"; do
    grep -qF "$needle" "$target.part" || {
      echo "license evidence $name lacks expected text: $needle" >&2
      rm -f "$target.part"
      exit 1
    }
  done
  mv "$target.part" "$target"
}
fetch_evidence "cves_1.0.0_project_page.html" "$LICENSE_PAGE_URL" \
  "Open Data Commons Attribution License v1.0" \
  "Anyone can access the files, as long as they conform to the terms of the specified license." \
  "10.13026/C2DW96" \
  "head-up-tilt"
fetch_evidence "cves_1.0.0_view_license.html" "$LICENSE_VIEW_URL" \
  "License for Cerebral Vasoregulation in Elderly with Stroke v1.0.0" \
  "Open Data Commons Attribution License (ODC-By) v1.0" \
  "intended to allow users to freely share, modify, and use this Database"

python3 "$RECIPE_DIR/scripts/cves_download_check.py" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
