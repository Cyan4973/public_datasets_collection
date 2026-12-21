#!/usr/bin/env bash
# Fetch the 120 in-scanner (ses-movie/func) EyeLink eyegaze recordings of
# OpenNeuro ds000113 (studyforrest), pinned by key, size and S3 ETag (= MD5)
# in runs.tsv, plus the small BIDS metadata used as evidence. The 120 in-lab
# sub-*/beh/ eyegaze files are never fetched.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="openneuro_ds000113_studyforrest_eyelink_pupil_area_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://s3.amazonaws.com/openneuro.org"
MAX_LISTING_PAGES=20

mkdir -p "$DOWNLOAD_DIR/metadata" "$DOWNLOAD_DIR/runs" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I -B "$RECIPE_DIR/scripts/download_tool.py")
CURL_COMMON=(curl -fsSL --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120)

die() { echo "ERROR: $*" >&2; exit 1; }

fetch_small() {  # url dest max_bytes
  local url="$1" dest="$2" max="$3"
  "${CURL_COMMON[@]}" --max-filesize "$max" -o "$dest.tmp" "$url" || die "fetch failed: $url"
  [ -s "$dest.tmp" ] || die "empty response: $url"
  mv -f "$dest.tmp" "$dest"
}

python3 -I -B "$RECIPE_DIR/scripts/selftest.py"

# 1. Dataset metadata (small; refreshed every run).
for name in dataset_description.json README CHANGES recording-eyegaze_physio.json task-movie_physio.json; do
  fetch_small "$BUCKET/ds000113/$name" "$DOWNLOAD_DIR/metadata/$name" 2000000
done
# License page (best effort: an outage of studyforrest.org must not block the
# recipe; check-metadata reports whether the PDDL statement was seen).
if ! "${CURL_COMMON[@]}" --max-time 60 --max-filesize 2000000 -o "$DOWNLOAD_DIR/metadata/studyforrest_access.html" \
    "https://www.studyforrest.org/access.html"; then
  echo "WARNING: could not fetch https://www.studyforrest.org/access.html"
  rm -f "$DOWNLOAD_DIR/metadata/studyforrest_access.html"
fi
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR"

# 2. Paginated S3 listing of ds000113/sub- (4,406 keys on 2026-12-20, so
#    several pages): the live ses-movie eyegaze set must equal runs.tsv.
rm -f "$DOWNLOAD_DIR"/metadata/listing_*.xml
cont=""
page=0
while :; do
  url="$BUCKET?list-type=2&prefix=ds000113/sub-&max-keys=1000"
  [ -z "$cont" ] || url="$url&continuation-token=$cont"
  fetch_small "$url" "$DOWNLOAD_DIR/metadata/listing_$(printf '%03d' "$page").xml" 5000000
  cont="$("${TOOL[@]}" listing-next "$DOWNLOAD_DIR/metadata/listing_$(printf '%03d' "$page").xml")"
  page=$((page + 1))
  [ -n "$cont" ] || break
  [ "$page" -lt "$MAX_LISTING_PAGES" ] || die "S3 listing exceeded $MAX_LISTING_PAGES pages"
done
"${TOOL[@]}" check-listing --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

# 3. The 120 runs: resumable .part download, then size + MD5(=ETag) + full
#    gzip/row validation before the final rename.
"${TOOL[@]}" requests --recipe-dir "$RECIPE_DIR" > "$DOWNLOAD_DIR/requests.tsv"
n=0
while IFS=$'\t' read -r url name size etag; do
  n=$((n + 1))
  dest="$DOWNLOAD_DIR/runs/$name"
  if [ -f "$dest" ] && [ -f "$dest.ok" ] && [ "$(stat -c %s "$dest")" = "$size" ] && [ "$(cat "$dest.ok")" = "$etag" ]; then
    echo "[$n/120] have $name"
    continue
  fi
  rm -f "$dest" "$dest.ok"
  part="$dest.part"
  for attempt in 1 2; do
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then rm -f "$part"; fi
    if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" -lt "$size" ]; then
      "${CURL_COMMON[@]}" -C - -o "$part" "$url" || die "download failed: $url"
    fi
    if "${TOOL[@]}" check-file --path "$part" --size "$size" --etag "$etag"; then
      mv -f "$part" "$dest"
      printf '%s' "$etag" > "$dest.ok"
      break
    fi
    echo "validation failed for $name (attempt $attempt); refetching from scratch"
    rm -f "$part"
    [ "$attempt" = 1 ] || die "$name failed validation twice"
  done
  echo "[$n/120] got $name"
done < "$DOWNLOAD_DIR/requests.tsv"

# 4. SHA-256 inventory of the pinned payloads.
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
