#!/usr/bin/env bash
# Download, for each of the 84 ENCODE long-read RNA-seq (PacBio Sequel II)
# alignments BAMs pinned in sources.tsv, only the leading 8 MiB
# (bytes 0-8388607) from the public unsigned encode-public S3 object URL.
# Whole BAMs (95-878 MB, 29.6 GB for the 84) are never fetched.
#
# Every response must be HTTP 206 with Content-Range total equal to the pinned
# file_size and the pinned S3 ETag; the stored prefix must be exactly
# 8,388,608 bytes, start with a BGZF header (1f8b0804 + BC subfield), inflate
# to 'BAM\1' with @HD SO:coordinate and @PG minimap2 VN:2.15-r905, and hold
# >= 1000 complete records (scripts/bamcigar.py check-prefix). HTML or any
# other payload is rejected. Resumable: a partial .part file is continued with
# a range request starting at its current size; completed prefixes are skipped.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="encode_lrrnaseq_sequel2_bam_cigar_op_word_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
EXPECTED_FILES=84
PREFIX_BYTES=8388608
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

mkdir -p "$DOWNLOAD_DIR/prefix" "$DOWNLOAD_DIR/headers" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID prefix_bytes=$PREFIX_BYTES"

python3 -I "$RECIPE_DIR/scripts/bamcigar.py" selftest

# ---------------------------------------------------------------- license --
POLICY="$DOWNLOAD_DIR/citing-encode.json"
curl --globoff -fsS --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
  -A "$UA" -H 'Accept: application/json' -o "$POLICY.part" \
  'https://www.encodeproject.org/help/citing-encode/?format=json'
mv "$POLICY.part" "$POLICY"
grep -q 'External data users may freely download, analyze and publish results based on any ENCODE data without restrictions' "$POLICY" || {
  echo "FATAL: ENCODE data-use policy sentence not found in $POLICY" >&2
  exit 1
}
echo "license ok: ENCODE Data Use Policy for External Users sentence present"

# ------------------------------------------------------------ per file --
fetch_prefix() {
  local acc="$1" size="$2" etag="$3" url="$4"
  local out="$DOWNLOAD_DIR/prefix/$acc.bam.prefix" part="$DOWNLOAD_DIR/prefix/$acc.bam.prefix.part"
  local hdr="$DOWNLOAD_DIR/headers/$acc.hdr"
  if [[ -f "$out" && "$(stat -c %s "$out")" == "$PREFIX_BYTES" ]]; then
    echo "skip $acc (prefix present)"
    return 0
  fi
  local attempt have
  for attempt in 1 2 3 4 5 6 7 8 9 10; do
    have=0
    [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    if (( have > PREFIX_BYTES )); then rm -f "$part"; have=0; fi
    if (( have == PREFIX_BYTES )); then break; fi
    rm -f "$hdr" "$part.chunk"
    local rc=0
    curl -fsS -A "$UA" --retry 5 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      -r "$have-$((PREFIX_BYTES - 1))" -D "$hdr" -o "$part.chunk" "$url" || rc=$?
    # validate transport pins on the final HTTP response block (also for a
    # stalled transfer, whose partial chunk is kept only if the pins match)
    local status="" crange="" retag="" pins_ok=1
    if [[ -f "$hdr" ]]; then
      status="$(grep -E '^HTTP/' "$hdr" | tail -n 1 | awk '{print $2}')"
      crange="$(grep -i '^content-range:' "$hdr" | tail -n 1 | tr -d '\r' | awk '{print $2, $3}')"
      retag="$(grep -i '^etag:' "$hdr" | tail -n 1 | tr -d '\r"' | awk '{print $2}')"
    fi
    [[ "$status" == 206 ]] || pins_ok=0
    [[ "$crange" == "bytes $have-$((PREFIX_BYTES - 1))/$size" ]] || pins_ok=0
    [[ "$retag" == "$etag" ]] || pins_ok=0
    if (( pins_ok )); then
      [[ -f "$part.chunk" ]] && cat "$part.chunk" >> "$part"
    elif (( rc == 0 )); then
      echo "FATAL: $acc response pins: HTTP '$status', Content-Range '$crange', ETag '$retag'" \
           "(expected 206, 'bytes $have-$((PREFIX_BYTES - 1))/$size', '$etag')" >&2
      rm -f "$part.chunk"
      return 1
    fi
    rm -f "$part.chunk"
    if (( rc != 0 )); then
      echo "warn: $acc curl attempt $attempt failed (exit $rc); resuming" >&2
      sleep 5
    fi
  done
  have="$(stat -c %s "$part" 2>/dev/null || echo 0)"
  [[ "$have" == "$PREFIX_BYTES" ]] || { echo "FATAL: $acc prefix incomplete ($have bytes)" >&2; return 1; }
  if ! python3 -I "$RECIPE_DIR/scripts/bamcigar.py" check-prefix "$part"; then
    echo "FATAL: $acc payload rejected; deleting" >&2
    rm -f "$part"
    return 1
  fi
  mv "$part" "$out"
  echo "ok $acc $(stat -c %s "$out") bytes"
}

n=0
while IFS=$'\t' read -r acc exp term cls brep size md5 etag url date nbam; do
  [[ "$acc" != accession ]] || continue
  [[ "$acc" =~ ^ENCFF[0-9A-Z]{6}$ ]] || { echo "FATAL: bad accession '$acc'" >&2; exit 1; }
  [[ "$size" =~ ^[0-9]+$ && "$md5" =~ ^[0-9a-f]{32}$ && "$etag" =~ ^[0-9a-f]{32}(-[0-9]+)?$ ]] || { echo "FATAL: bad pins for $acc" >&2; exit 1; }
  [[ "$url" =~ ^https://encode-public\.s3\.amazonaws\.com/[0-9]{4}/[0-9]{2}/[0-9]{2}/[0-9a-f-]{36}/$acc\.bam$ ]] || { echo "FATAL: bad url $url" >&2; exit 1; }
  (( size > 4 * PREFIX_BYTES )) || { echo "FATAL: $acc file_size $size too small for the prefix plan" >&2; exit 1; }
  fetch_prefix "$acc" "$size" "$etag" "$url"
  n=$((n + 1))
done < "$SOURCES"
[[ "$n" == "$EXPECTED_FILES" ]] || { echo "FATAL: expected $EXPECTED_FILES pinned files, got $n" >&2; exit 1; }

total="$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n stored_bytes=$total"
