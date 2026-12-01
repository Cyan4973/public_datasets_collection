#!/usr/bin/env bash
# Download the 12 pinned DMSP F18 2013 nightly OIS visible-band COGs listed in
# sources.tsv (353,305,788 bytes total) from the public World Bank Light Every
# Night bucket (s3://globalnightlight, us-east-1; plain anonymous HTTPS GET).
# Only the .vis.co.tif layer is fetched (no tir/flag/samples/li, no JSON).
#
# Per file: a HEAD request must report the pinned Content-Length and ETag
# (detects upstream revisions before any transfer), then resumable curl into a
# .part file, then the local payload must match the pinned size, the pinned
# single-part S3 ETag (= MD5 of the file), and the expected layout (classic
# little-endian TIFF, IFD0 = pinned width x height, uint8, LZW, predictor 1,
# 256x256 tiles, 30-arcsec pixel scale, overview IFDs; corner tiles and the
# largest tile LZW-decode to values in 0..63 or 255) before it is renamed into
# place. SHA-256 of each accepted file is recorded in download_plan.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="worldbank_len_dmsp_ols_night_vis_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SEG_DIR="$DOWNLOAD_DIR/segments"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECKER="$RECIPE_DIR/scripts/dmsp_cog.py"
UA="openzl-public-datasets-dmsp-download/1.0"
EXPECTED_FILES=12
EXPECTED_BYTES=353305788

mkdir -p "$SEG_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# sources.tsv columns: 1 filename 2 start_utc 3 size_bytes 4 etag 5 last_modified
# 6 width 7 height 8 west 9 north 10 est_valid_px 11 est_mode_fraction 12 url
first_url="$(awk -F'\t' 'NR==2{print $12}' "$SOURCES")"
code="$(curl --globoff --silent --show-error --location --range 0-0 --max-time 60 \
  --retry 5 --retry-delay 5 --user-agent "$UA" --output /dev/null --write-out '%{http_code}' "$first_url")"
[[ "$code" = "206" || "$code" = "200" ]] || { echo "liveness check failed http=$code url=$first_url" >&2; exit 1; }
echo "liveness ok http=$code"

validate() {  # path name size etag width height -> 0 ok, 1 size/MD5 mismatch, 2 exact bytes but layout check failed
  local path="$1" name="$2" size="$3" etag="$4" width="$5" height="$6" got
  [[ -f "$path" ]] || return 1
  got="$(stat -c %s "$path")"
  [[ "$got" = "$size" ]] || { echo "size mismatch $name got=$got want=$size" >&2; return 1; }
  got="$(md5sum "$path" | awk '{print $1}')"
  [[ "$got" = "$etag" ]] || { echo "MD5/ETag mismatch $name got=$got want=$etag" >&2; return 1; }
  python3 -I "$CHECKER" check-file "$path" "$width" "$height" >/dev/null \
    || { echo "layout check failed $name (bytes match the pinned MD5)" >&2; return 2; }
  return 0
}

remote_matches() {  # url size etag -> 0 if HEAD reports the pinned size and ETag
  local url="$1" size="$2" etag="$3" hdr len tag
  hdr="$(curl --globoff --silent --show-error --head --location --max-time 60 \
    --retry 5 --retry-delay 5 --user-agent "$UA" "$url" | tr -d '\r')"
  len="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
  tag="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}' | tr -d '"')"
  [[ "$len" = "$size" && "$tag" = "$etag" ]] && return 0
  echo "remote object changed: $url content-length=$len etag=$tag (pinned $size $etag)" >&2
  return 1
}

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'filename\tstart_utc\tsize_bytes\tetag\tsha256\turl\n' > "$plan.tmp"
count=0
bytes=0
fetched=0
while IFS=$'\t' read -r name start size etag last_modified width height west north est_valid est_mode url; do
  [[ "$name" != "filename" ]] || continue
  target="$SEG_DIR/$name"
  if validate "$target" "$name" "$size" "$etag" "$width" "$height" 2>/dev/null; then
    echo "already present and valid: $name"
  else
    rm -f "$target"
    remote_matches "$url" "$size" "$etag" || exit 1
    part="$target.part"
    ok=0
    for attempt in 1 2 3 4 5; do
      if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then rm -f "$part"; fi
      if [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; then
        echo "fetching $name ($size bytes) attempt=$attempt"
        curl --globoff --fail --silent --show-error --location -C - \
          --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 --max-filesize 50000000 \
          --user-agent "$UA" --output "$part" "$url" \
          || { echo "curl failed $name attempt=$attempt" >&2; sleep 5; continue; }
      fi
      rc=0
      validate "$part" "$name" "$size" "$etag" "$width" "$height" || rc=$?
      if (( rc == 0 )); then
        mv "$part" "$target"
        ok=1
        break
      fi
      if (( rc == 2 )); then
        # The payload is byte-identical to the pinned object, so re-fetching
        # cannot help: keep the .part (a re-run re-validates it without
        # transfer) and stop so the checker can be fixed.
        echo "pinned payload fails the layout/decode check: $name; kept $part" >&2
        exit 1
      fi
      echo "invalid payload $name attempt=$attempt; discarding partial file" >&2
      rm -f "$part"
    done
    (( ok == 1 )) || { echo "giving up on $name" >&2; exit 1; }
    fetched=$((fetched + 1))
  fi
  sha="$(sha256sum "$target" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$name" "$start" "$size" "$etag" "$sha" "$url" >> "$plan.tmp"
  count=$((count + 1))
  bytes=$((bytes + size))
  echo "ok $name start=$start size=$size sha256=$sha"
done < "$SOURCES"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $count (want $EXPECTED_FILES)" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $bytes (want $EXPECTED_BYTES)" >&2; exit 1; }
stray="$(find "$SEG_DIR" -type f ! -name '*.night.OIS.vis.co.tif' | wc -l)"
[[ "$stray" = "0" ]] || { echo "unexpected extra files in $SEG_DIR" >&2; exit 1; }
mv "$plan.tmp" "$plan"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_this_run=$fetched"
