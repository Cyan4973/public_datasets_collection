#!/usr/bin/env bash
# Footer-driven range projection of the Adastra 90-day job telemetry parquet
# (Zenodo-ML/Adastra-MI250-GENOA-90days-Telemetry, HF mirror of Zenodo 10.5281/zenodo.21834931,
# CC BY 4.0), pinned revision. The whole object is 1,330,883,394 B; this fetches ONLY:
#   * the 8-byte parquet trailer and the 242,403-byte footer
#   * the partition, num_nodes_alloc and job_id column chunks of all 40 row groups (334,612 B)
#   * the node_power_consumption.list.element column chunk of every row group whose DECODED
#     partition column contains 'genoa' (row groups 0-23, 268,627,844 B)
# Total 269,204,867 B. mem/cpu power siblings, user/group ids and all other columns are never
# fetched.
# Validation: the resolve redirect must report the pinned X-Linked-Size and X-Linked-ETag (LFS
# sha256), every range response must be HTTP 206 with exactly the requested length and a
# Content-Range total equal to the pinned size, the footer must have the pinned length and sha256,
# both chunk plans must sum to the pinned byte counts, and every fetched chunk must decode fully
# (row counts, list structure, at least 1000 selected jobs).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_adastra_genoa_job_node_power_trace_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REV="0a69007017d743716080c1f890a268307b116d62"
FILE="AdastaJobsMix_90days.parquet"
URL="https://huggingface.co/datasets/Zenodo-ML/Adastra-MI250-GENOA-90days-Telemetry/resolve/$REV/$FILE"
SIZE=1330883394
LFS_SHA256="a71461119f9a09e2a51dc712b251ab42ae0f71ccce92555c6733ec992a9cbf27"
FOOTER_LEN=242403
FOOTER_SHA256="4037342ac7c2598257569cb1873c07a111fcfcc76aa2fe2415f6b8044bcaddee"
SMALL_CHUNKS=120
SMALL_BYTES=334612
POWER_CHUNKS=24
POWER_BYTES=268627844
UA="openzl-public-datasets-adastra-power/1.0"
PY=(python3 -I -B "$RECIPE_DIR/scripts/adastra_power.py")

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REV"

python3 -I -B "$RECIPE_DIR/scripts/selftest_adastra_pq.py"

# range_get START LENGTH DEST : exact-length 206 response of the pinned object, or failure.
# A complete file of the right length is kept (re-runs resume chunk by chunk).
range_get() {
  local start="$1" len="$2" dest="$3" end code got crange
  end=$((start + len - 1))
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" = "$len" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    return 0
  fi
  rm -f "$dest" "$dest.part" "$dest.hdr"
  for attempt in 1 2 3 4 5 6; do
    code="$(curl --silent --show-error --location --range "$start-$end" \
      --max-filesize $((len + 4096)) --speed-limit 1024 --speed-time 120 \
      --retry 5 --retry-delay 5 --retry-all-errors --user-agent "$UA" \
      --dump-header "$dest.hdr" --output "$dest.part" --write-out '%{http_code}' "$URL" || true)"
    got="$(stat -c %s "$dest.part" 2>/dev/null || echo 0)"
    crange="$(tr -d '\r' < "$dest.hdr" 2>/dev/null | awk -F': ' 'tolower($1)=="content-range"{v=$2} END{print v}')"
    if [ "$code" = "206" ] && [ "$got" = "$len" ] && [ "$crange" = "bytes $start-$end/$SIZE" ]; then
      mv "$dest.part" "$dest"
      rm -f "$dest.hdr"
      return 0
    fi
    echo "range_get retry $attempt: bytes=$start-$end http=$code got=$got content-range='$crange'" >&2
    rm -f "$dest.part" "$dest.hdr"
    sleep $((attempt * 5))
  done
  echo "ERROR: range GET failed: bytes=$start-$end" >&2
  return 1
}

# 1. pin check: the resolve redirect advertises the LFS object size and sha256
head="$(curl --silent --show-error --head --max-time 60 --retry 5 --retry-delay 5 \
  --retry-all-errors --user-agent "$UA" "$URL" | tr -d '\r')"
r_size="$(awk -F': ' 'tolower($1)=="x-linked-size"{v=$2} END{print v}' <<<"$head")"
r_etag="$(awk -F': ' 'tolower($1)=="x-linked-etag"{v=$2} END{print v}' <<<"$head" | tr -d '"')"
if [ "$r_size" != "$SIZE" ] || [ "$r_etag" != "$LFS_SHA256" ]; then
  echo "ERROR: remote object differs: x-linked-size=$r_size x-linked-etag=$r_etag (pinned $SIZE $LFS_SHA256)" >&2
  exit 1
fi
echo "pin ok size=$SIZE lfs_sha256=$LFS_SHA256"

# 2. footer: trailer -> pinned length -> exact footer range -> pinned sha256
range_get $((SIZE - 8)) 8 "$DOWNLOAD_DIR/tail8.bin"
meta_len="$("${PY[@]}" footer-len "$DOWNLOAD_DIR/tail8.bin")"
if [ $((meta_len + 8)) != "$FOOTER_LEN" ]; then
  echo "ERROR: footer length $((meta_len + 8)) != pinned $FOOTER_LEN" >&2
  exit 1
fi
range_get $((SIZE - FOOTER_LEN)) "$FOOTER_LEN" "$DOWNLOAD_DIR/footer.bin"
if [ "$(sha256sum "$DOWNLOAD_DIR/footer.bin" | cut -d' ' -f1)" != "$FOOTER_SHA256" ]; then
  echo "ERROR: footer sha256 differs from the pinned value" >&2
  rm -f "$DOWNLOAD_DIR/footer.bin"
  exit 1
fi
echo "footer ok len=$FOOTER_LEN sha256=$FOOTER_SHA256"

# fetch_plan PLAN_TSV EXPECTED_CHUNKS EXPECTED_BYTES
fetch_plan() {
  local plan="$1" want_n="$2" want_b="$3" n=0 b=0 rg col start len
  while IFS=$'\t' read -r rg col start len; do
    range_get "$start" "$len" "$DOWNLOAD_DIR/rg$(printf %02d "$rg").$col.bin"
    n=$((n + 1))
    b=$((b + len))
  done < "$plan"
  if [ "$n" != "$want_n" ] || [ "$b" != "$want_b" ]; then
    echo "ERROR: plan $(basename "$plan") fetched $n chunks / $b B, pinned $want_n / $want_b" >&2
    exit 1
  fi
  echo "plan $(basename "$plan") ok chunks=$n bytes=$b"
}

# 3. selector chunks of all row groups
"${PY[@]}" plan-small "$DOWNLOAD_DIR/footer.bin" "$SIZE" > "$DOWNLOAD_DIR/plan_small.tsv"
fetch_plan "$DOWNLOAD_DIR/plan_small.tsv" "$SMALL_CHUNKS" "$SMALL_BYTES"

# 4. node power chunks of the row groups that hold genoa rows (decided from decoded partitions)
"${PY[@]}" plan-power "$DOWNLOAD_DIR/footer.bin" "$SIZE" "$DOWNLOAD_DIR" > "$DOWNLOAD_DIR/plan_power.tsv"
fetch_plan "$DOWNLOAD_DIR/plan_power.tsv" "$POWER_CHUNKS" "$POWER_BYTES"

# 5. semantic validation: decode every fetched chunk and run the job selection
"${PY[@]}" check "$DOWNLOAD_DIR" "$SIZE"

echo "[$(date -Is)] download done dataset=$DATASET_ID fetched_bytes=$((8 + FOOTER_LEN + SMALL_BYTES + POWER_BYTES))"
