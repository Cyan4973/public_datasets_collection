#!/usr/bin/env bash
# Fetch the license evidence and, for every insertion pinned in sources.tsv,
# the spikes.samples NPY and the pykilosort log of IBL's 2024 spike-sorting
# re-run (revision folder alf/probeNN/pykilosort/#2024-05-06#/, pykilosort
# 1.7.0) plus the SpikeGLX .ap.meta sidecar (key, size, ETag pinned) from the
# public AWS Open Data bucket ibl-brain-wide-map-public.
# '#' in keys is sent as %23 (a raw '#' would be dropped as a URL fragment);
# locally the revision folder '#2024-05-06#' becomes 'rev_2024-05-06'.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ibl_bwm_pykilosort_spike_sample_index_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET_URL="https://ibl-brain-wide-map-public.s3.amazonaws.com"
LICENSE_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/ibl-brain-wide-map.yaml"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/ibl_spikes.py"
UA="openzl-public-datasets-ibl-spikes/1.0"
REV='#2024-05-06#'
REV_LOCAL='rev_2024-05-06'

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/files" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" selftest

# --- license evidence (small; refreshed every run)
lic="$DOWNLOAD_DIR/license/ibl-brain-wide-map.yaml"
curl -fsSL --retry 5 --retry-delay 2 --max-time 120 --user-agent "$UA" -o "$lic.part" "$LICENSE_URL"
mv "$lic.part" "$lic"
grep -q "CC-BY 4.0" "$lic" || { echo "license YAML no longer states CC-BY 4.0" >&2; exit 1; }
grep -q "arn:aws:s3:::ibl-brain-wide-map-public" "$lic" || { echo "license YAML no longer names the bucket" >&2; exit 1; }
echo "license ok: $(grep -m1 -i '^License' "$lic")"

# drop files of earlier selections that sources.tsv no longer pins (own download dir only)
python3 -I "$TOOL" prune --sources "$SOURCES" --downloads "$DOWNLOAD_DIR"

# fetch <key> <size> <etag> <kind>
fetch() {
  local key="$1" size="$2" etag="$3" kind="$4"
  local rel="${key#data/}"
  rel="${rel//"$REV"/$REV_LOCAL}"
  case "$rel" in *'#'*|*..*) echo "unexpected key: $key" >&2; exit 1 ;; esac
  local url="$BUCKET_URL/${key//\#/%23}"
  local dest="$DOWNLOAD_DIR/files/$rel"
  mkdir -p "$(dirname "$dest")"
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" = "$size" ] && [ -f "$dest.ok" ] && [ "$(cat "$dest.ok")" = "$etag" ]; then
    return 0
  fi
  rm -f "$dest" "$dest.ok"
  echo "[$(date -Is)] fetch $kind $key ($size bytes)"
  if [ -f "$dest.part" ] && [ "$(stat -c %s "$dest.part")" -ge "$size" ]; then
    # a complete .part from an interrupted run: re-read only the headers
    curl -fsSI --retry 5 --retry-delay 2 --max-time 120 --user-agent "$UA" \
      -o "$dest.headers" "$url"
  else
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      -D "$dest.headers" -o "$dest.part" "$url"
  fi
  local got hdr_etag
  got="$(stat -c %s "$dest.part")"
  if [ "$got" != "$size" ]; then
    echo "size mismatch for $key: got $got expected $size" >&2; rm -f "$dest.part"; exit 1
  fi
  hdr_etag="$(tr -d '\r' < "$dest.headers" | awk 'tolower($1)=="etag:"{e=$2} END{gsub(/"/,"",e); print e}')"
  if [ "$hdr_etag" != "$etag" ]; then
    echo "ETag changed for $key: got $hdr_etag expected $etag" >&2; rm -f "$dest.part"; exit 1
  fi
  # content check: single-part ETag = MD5; multipart ETag = MD5 of part MD5s, part size
  # searched (8/16/32/64 MiB ... consistent with size and part count), not assumed
  python3 -I "$TOOL" check-download --kind "$kind" --file "$dest.part" --size "$size" --etag "$etag"
  mv "$dest.part" "$dest"
  rm -f "$dest.headers"
  printf '%s' "$etag" > "$dest.ok"
}

n_total=0; bytes=0
while IFS=$'\t' read -r order lab subject date number probe key size etag modified log_key log_size log_etag meta_key meta_size meta_etag; do
  [ "$order" = "order" ] && continue
  n_total=$((n_total + 1))
  # only the #2024-05-06# pykilosort revision folder is allowed; the meta has no '#'
  for k in "$key" "$log_key"; do
    case "$k" in *"/pykilosort/$REV/"*) ;; *) echo "key outside the $REV revision folder: $k" >&2; exit 1 ;; esac
    rest="${k#*"/pykilosort/$REV/"}"
    case "$rest" in *'#'*) echo "extra '#' in key: $k" >&2; exit 1 ;; esac
  done
  case "$meta_key" in *'#'*) echo "meta key with '#': $meta_key" >&2; exit 1 ;; esac
  fetch "$meta_key" "$meta_size" "$meta_etag" meta
  fetch "$log_key" "$log_size" "$log_etag" log
  fetch "$key" "$size" "$etag" samples
  bytes=$((bytes + size + log_size + meta_size))
done < "$SOURCES"

expected="$(($(wc -l < "$SOURCES") - 1))"
[ "$n_total" -eq "$expected" ] && [ "$n_total" -ge 24 ] || { echo "sources.tsv rows: $n_total" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID insertions=$n_total bytes=$bytes"
