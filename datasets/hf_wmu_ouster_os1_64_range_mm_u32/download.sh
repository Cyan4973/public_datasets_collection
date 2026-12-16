#!/usr/bin/env bash
# Fetch, from the Hugging Face dataset AD-Assurance-Lab/ouster-lidar-drives at
# the pinned revision, only what the recipe keeps:
#   * README.md (dataset card: licence and schema evidence), 9,661 B
#   * for each of the 47 niro_2021/*/lidar/scans_*.parquet files (pins.tsv):
#       - the parquet footer, as an exact suffix range of footer_bytes
#       - one range_mm column chunk (one 50-scan row group), as a byte range
#         [chunk_offset, chunk_offset + chunk_bytes)
# Total about 216.5 MB (the full files are 13.9 GB). Every range response
# must be HTTP 206 with the pinned Content-Range and file size; footers must
# match their pinned sha256 and offsets; every chunk must decode to 50 rows of
# exactly 65,536 non-null uint32 values < 2^20 with plausible no-return
# structure before it is kept. Re-runs skip files already validated.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_wmu_ouster_os1_64_range_mm_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SCRIPTS="$RECIPE_DIR/scripts"
PINS="$RECIPE_DIR/pins.tsv"
UA="openzl-public-datasets-wmu-ouster/1.0"
export PYTHONDONTWRITEBYTECODE=1

REV="ffb426ec2b7bb88fcdaa3c9b5e16980ebaf246ad"
BASE="https://huggingface.co/datasets/AD-Assurance-Lab/ouster-lidar-drives/resolve/$REV"
README_SHA256="8209d09e8755bebdfadddb3fa2440802d95463e1bb936f3722809c28cfeea795"
README_BYTES=9661

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REV"

size_of() { stat -L -c %s "$1"; }
sha_of() { sha256sum "$1" | awk '{print $1}'; }

python3 -I "$SCRIPTS/selftest_owpq.py"

# 1. Dataset card.
readme="$DOWNLOAD_DIR/README.md"
if [ -f "$readme" ] && [ "$(size_of "$readme")" = "$README_BYTES" ] && [ "$(sha_of "$readme")" = "$README_SHA256" ]; then
  echo "cache_hit file=README.md"
else
  rm -f "$readme" "$readme.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 120 --max-filesize 1000000 --user-agent "$UA" --output "$readme.part" "$BASE/README.md"
  mv "$readme.part" "$readme"
fi
python3 -I "$SCRIPTS/ouster_range.py" check-readme "$readme" || { rm -f "$readme"; exit 1; }

# fetch_range URL FIRST LAST FILE_SIZE OUT : one ranged GET, checked for 206 +
# exact Content-Range + exact length. Ranges are small (<= 6.1 MB), so a failed
# attempt restarts the range; transfers are bounded by stall, not wall time.
fetch_range() {
  local url="$1" first="$2" last="$3" fsize="$4" out="$5"
  local want="bytes $first-$last/$fsize" n=$(( last - first + 1 )) attempt=0
  while :; do
    attempt=$((attempt + 1))
    rm -f "$out.part" "$out.hdr"
    if curl --fail --location --silent --show-error \
         --retry 10 --retry-delay 5 --retry-all-errors \
         --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
         --user-agent "$UA" --range "$first-$last" \
         --dump-header "$out.hdr" --output "$out.part" "$url"; then
      local status range
      status="$(grep -E '^HTTP/' "$out.hdr" | tail -n 1 | awk '{print $2}')"
      range="$(grep -i '^content-range:' "$out.hdr" | tail -n 1 | cut -d' ' -f2- | tr -d '\r')"
      if [ "$status" = "206" ] && [ "$range" = "$want" ] && [ "$(size_of "$out.part")" = "$n" ]; then
        rm -f "$out.hdr"
        return 0
      fi
      echo "bad range response status=$status content_range='$range' want='$want' bytes=$(size_of "$out.part") (attempt $attempt)" >&2
    else
      echo "curl failed for $url range $first-$last (attempt $attempt)" >&2
    fi
    if [ "$attempt" -ge 5 ]; then
      rm -f "$out.part" "$out.hdr"
      echo "FATAL: giving up on $url range $first-$last; re-run download.sh to retry" >&2
      return 1
    fi
    sleep $((attempt * 5))
  done
}

# 2. Footers and range_mm column chunks.
sums="$DOWNLOAD_DIR/chunk_sha256.tsv"
touch "$sums"
total=0
n=0
while IFS=$'\t' read -r -u 3 path fsize lfs fbytes fsha frows nrg rg rgrows coff cbytes nvals codec; do
  [ "$path" = "path" ] && continue
  n=$((n + 1))
  drive="$(echo "$path" | cut -d/ -f2)"
  stem="$(basename "$path" .parquet)"
  mkdir -p "$DOWNLOAD_DIR/$drive"
  frel="$drive/$stem.footer.bin"
  crel="$drive/$stem.rg$rg.range_mm.chunk.bin"
  footer="$DOWNLOAD_DIR/$frel"
  chunk="$DOWNLOAD_DIR/$crel"
  url="$BASE/$path"

  if [ -f "$footer" ] && [ "$(size_of "$footer")" = "$fbytes" ] && [ "$(sha_of "$footer")" = "$fsha" ]; then
    :
  else
    rm -f "$footer"
    fetch_range "$url" $((fsize - fbytes)) $((fsize - 1)) "$fsize" "$footer"
    mv "$footer.part" "$footer"
  fi
  python3 -I "$SCRIPTS/ouster_range.py" check-footer "$PINS" "$path" "$footer" >/dev/null \
    || { echo "FATAL: footer of $path failed validation; removed" >&2; rm -f "$footer"; exit 1; }

  recorded="$(awk -F'\t' -v k="$crel" '$1==k{print $2}' "$sums" | tail -n 1)"
  if [ -f "$chunk" ] && [ "$(size_of "$chunk")" = "$cbytes" ] && [ -n "$recorded" ] && [ "$(sha_of "$chunk")" = "$recorded" ]; then
    echo "[$n/47] cache_hit $crel"
  else
    rm -f "$chunk"
    fetch_range "$url" "$coff" $((coff + cbytes - 1)) "$fsize" "$chunk"
    if ! python3 -I "$SCRIPTS/ouster_range.py" check-chunk "$PINS" "$path" "$footer" "$chunk.part"; then
      echo "FATAL: range_mm chunk of $path failed semantic validation; removed" >&2
      rm -f "$chunk.part"
      exit 1
    fi
    mv "$chunk.part" "$chunk"
    awk -F'\t' -v k="$crel" '$1!=k' "$sums" > "$sums.tmp"
    printf '%s\t%s\n' "$crel" "$(sha_of "$chunk")" >> "$sums.tmp"
    mv "$sums.tmp" "$sums"
    echo "[$n/47] fetched $crel bytes=$cbytes"
  fi
  total=$((total + fbytes + cbytes))
done 3< "$PINS"

if [ "$n" != 47 ] || [ "$(wc -l < "$sums")" != 47 ]; then
  echo "FATAL: expected 47 validated chunks, have n=$n recorded=$(wc -l < "$sums")" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=47 bytes=$((total + README_BYTES))"
