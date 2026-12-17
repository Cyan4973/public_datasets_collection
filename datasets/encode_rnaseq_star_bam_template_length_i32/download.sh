#!/usr/bin/env bash
# Download, for each of the 109 ENCODE BAMs pinned in sources.tsv, only:
#   - the first 256 KiB (BGZF block 0 with the BAM header: @HD, @PG, @SQ),
#   - 48 KiB bisection probes (deleted after their first-record key is logged
#     in keys.tsv) that locate the 8 genomic loci of targets.tsv in the
#     coordinate-sorted file (ENCODE publishes no .bai index),
#   - one 2 MiB window per locus, starting at the last probe whose first record
#     lies before the locus.
# Whole BAMs (0.75-65 GB, ~1.6 TB for the 109) are never fetched. Every range
# must come back HTTP 206 with Content-Range total = pinned file_size and the
# pinned S3 ETag; every window is decoded (BGZF CRC, BAM record checks) before
# it is accepted. Resumable: completed files are skipped and partial loci
# reuse their logged probes.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="encode_rnaseq_star_bam_template_length_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
EXPECTED_FILES=109
PARALLEL="${ENCODE_TLEN_PARALLEL:-6}"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR/files"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID parallel=$PARALLEL"

python3 -I "$RECIPE_DIR/scripts/bamtlen.py" selftest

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
while IFS=$'\t' read -r acc exp term brep trep size md5 etag url; do
  [[ "$acc" != accession ]] || continue
  [[ "$acc" =~ ^ENCFF[0-9A-Z]{6}$ ]] || { echo "bad accession '$acc'" >&2; exit 1; }
  [[ "$size" =~ ^[0-9]+$ && "$md5" =~ ^[0-9a-f]{32}$ && "$etag" =~ ^[0-9a-f]{32}(-[0-9]+)?$ ]] || { echo "bad pins for $acc" >&2; exit 1; }
  [[ "$url" =~ ^https://encode-public\.s3\.amazonaws\.com/[0-9]{4}/[0-9]{2}/[0-9]{2}/[0-9a-f-]{36}/$acc\.bam$ ]] || { echo "bad url $url" >&2; exit 1; }
  (( size > 50 * 1024 * 1024 )) || { echo "FATAL: $acc file_size $size smaller than the fetch plan" >&2; exit 1; }
  printf '%s\t%s\t%s\t%s\n' "$acc" "$size" "$etag" "$url" >> "$JOBS.part"
  n=$((n + 1))
done < "$SOURCES"
mv "$JOBS.part" "$JOBS"
[[ "$n" == "$EXPECTED_FILES" ]] || { echo "FATAL: expected $EXPECTED_FILES pinned files, got $n" >&2; exit 1; }

# ------------------------------------------------------------ per file --
export RECIPE_DIR DOWNLOAD_DIR LOG_DIR
set +e
xargs -P "$PARALLEL" -L 1 bash -c '
  acc="$0"; size="$1"; etag="$2"; url="$3"
  if bash "$RECIPE_DIR/scripts/fetch_one.sh" "$acc" "$size" "$etag" "$url" "$DOWNLOAD_DIR/$acc" \
       > "$LOG_DIR/files/$acc.log" 2>&1; then
    tail -n 1 "$LOG_DIR/files/$acc.log"
  else
    echo "FAILED $acc (see logs/'"$DATASET_ID"'/files/$acc.log)"; tail -n 3 "$LOG_DIR/files/$acc.log"; exit 255
  fi
' < <(tr '\t' ' ' < "$JOBS")
rc=$?
set -e
[[ "$rc" == 0 ]] || { echo "FATAL: per-file fetch failed (xargs exit $rc); re-run to resume" >&2; exit 1; }

# ------------------------------------------------------------- summary --
SUMMARY="$DOWNLOAD_DIR/download_summary.tsv"
printf 'accession\tstatus\tfetched_bytes\tstored_bytes\tprobes\n' > "$SUMMARY.part"
ok=0; excl=0; fetched=0
while IFS=$'\t' read -r acc size etag url; do
  d="$DOWNLOAD_DIR/$acc"
  if [[ -f "$d/done.ok" ]]; then
    st=ok; ok=$((ok + 1))
    [[ "$(tail -n +1 "$d/windows.tsv" | wc -l)" == 8 ]] || { echo "FATAL: $acc windows.tsv incomplete" >&2; exit 1; }
  elif [[ -f "$d/excluded" ]]; then
    st="excluded:$(cat "$d/excluded")"; excl=$((excl + 1))
  else
    echo "FATAL: $acc neither done nor excluded" >&2; exit 1
  fi
  fb="$(cat "$d/fetched_bytes" 2>/dev/null || echo 0)"
  fetched=$((fetched + fb))
  printf '%s\t%s\t%s\t%s\t%s\n' "$acc" "$st" "$fb" "$(du -sb "$d" | cut -f1)" "$(wc -l < "$d/keys.tsv" 2>/dev/null || echo 0)" >> "$SUMMARY.part"
done < "$JOBS"
mv "$SUMMARY.part" "$SUMMARY"
(( ok >= 100 )) || { echo "FATAL: only $ok files completed ($excl excluded)" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID ok=$ok excluded=$excl fetched_bytes=$fetched stored_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
