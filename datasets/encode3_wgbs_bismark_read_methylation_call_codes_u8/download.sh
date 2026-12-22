#!/usr/bin/env bash
# Download, for each of the 45 ENCODE3 WGBS experiments pinned in sources.tsv
# (single-end Bismark v0.15.0 / Bowtie1 alignment BAM, lowest accession per
# experiment), only the fixed first 2 MiB (bytes 0-2097151) of the BAM from
# the public encode-public S3 bucket. Whole BAMs (0.13-391 GB each) are never
# fetched. Every response must be HTTP 206 with Content-Range total equal to
# the pinned file_size and the pinned S3 ETag, and every prefix is decoded
# (BGZF CRC32/ISIZE, BAM header pins: SO:unsorted, Bismark v0.15.0 --bowtie1
# single-end, GRCh38; every complete record must carry a valid XM:Z call
# string) before it is accepted. Re-running skips validated files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="encode3_wgbs_bismark_read_methylation_call_codes_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
EXPECTED_FILES=45
PARALLEL="${ENCODE_WGBS_PARALLEL:-4}"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR/files"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID parallel=$PARALLEL"

python3 -I "$RECIPE_DIR/scripts/bsxm.py" selftest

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

# --------------------------------------------------------- pinned list --
n=0
JOBS="$DOWNLOAD_DIR/jobs.tsv"
: > "$JOBS.part"
declare -A seen_exp=()
while IFS=$'\t' read -r acc exp term cls rlen size md5 etag url; do
  [[ "$acc" != accession ]] || continue
  [[ "$acc" =~ ^ENCFF[0-9A-Z]{6}$ && "$exp" =~ ^ENCSR[0-9A-Z]{6}$ ]] || { echo "bad accession '$acc' / '$exp'" >&2; exit 1; }
  [[ -z "${seen_exp[$exp]:-}" ]] || { echo "FATAL: experiment $exp pinned twice" >&2; exit 1; }
  seen_exp[$exp]=1
  [[ "$size" =~ ^[0-9]+$ && "$md5" =~ ^[0-9a-f]{32}$ && "$etag" =~ ^[0-9a-f]{32}(-[0-9]+)?$ ]] || { echo "bad pins for $acc" >&2; exit 1; }
  [[ "$url" =~ ^https://encode-public\.s3\.amazonaws\.com/[0-9]{4}/[0-9]{2}/[0-9]{2}/[0-9a-f-]{36}/$acc\.bam$ ]] || { echo "bad url $url" >&2; exit 1; }
  (( size > 64 * 1024 * 1024 )) || { echo "FATAL: $acc file_size $size unexpectedly small" >&2; exit 1; }
  printf '%s %s %s %s\n' "$acc" "$size" "$etag" "$url" >> "$JOBS.part"
  n=$((n + 1))
done < "$SOURCES"
mv "$JOBS.part" "$JOBS"
[[ "$n" == "$EXPECTED_FILES" ]] || { echo "FATAL: expected $EXPECTED_FILES pinned files, got $n" >&2; exit 1; }

# ------------------------------------------------------------ per file --
export RECIPE_DIR DOWNLOAD_DIR LOG_DIR DATASET_ID
set +e
xargs -P "$PARALLEL" -L 1 bash -c '
  acc="$0"
  if bash "$RECIPE_DIR/scripts/fetch_one.sh" "$0" "$1" "$2" "$3" "$DOWNLOAD_DIR" > "$LOG_DIR/files/$acc.log" 2>&1; then
    tail -n 1 "$LOG_DIR/files/$acc.log"
  else
    echo "FAILED $acc (see logs/$DATASET_ID/files/$acc.log)"; tail -n 3 "$LOG_DIR/files/$acc.log"; exit 255
  fi
' < "$JOBS"
rc=$?
set -e
[[ "$rc" == 0 ]] || { echo "FATAL: per-file fetch failed (xargs exit $rc); re-run to resume" >&2; exit 1; }

# ------------------------------------------------------------- summary --
ok=0
while read -r acc size etag url; do
  [[ -f "$DOWNLOAD_DIR/$acc.ok" && "$(stat -c %s "$DOWNLOAD_DIR/$acc.prefix.bam")" == 2097152 ]] || { echo "FATAL: $acc not validated" >&2; exit 1; }
  ok=$((ok + 1))
done < "$JOBS"
[[ "$ok" == "$EXPECTED_FILES" ]] || { echo "FATAL: only $ok of $EXPECTED_FILES prefixes validated" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$ok stored_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
