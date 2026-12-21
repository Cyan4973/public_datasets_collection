#!/usr/bin/env bash
# Download the 62 pinned whole Thesios CSV shards (cluster1_16TB and
# cluster2_16TB, every other day 2024-01-15..2024-03-15, one shard per
# cluster-day, see scripts/shards.tsv) from the public GCS bucket
# thesios-io-traces, plus the bucket README (field semantics + CC-BY notice)
# and LICENSE (CC BY 4.0 legal text). Every shard GET carries
# x-goog-if-generation-match on the pinned generation (HTTP 412 if the object
# was replaced), resumes with curl -C -, and is accepted only after size,
# MD5 (GCS md5Hash), exact CSV header and a full row-structure check.
# Network I/O is curl only; Python only inspects what curl fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="google_thesios_hdd_io_disk_time_ns_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SHARD_DIR="$DOWNLOAD_DIR/shards"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://storage.googleapis.com/thesios-io-traces"
UA="openzl-public-datasets-thesios/1.0"
SHARDS_TSV="$RECIPE_DIR/scripts/shards.tsv"

mkdir -p "$DOWNLOAD_DIR" "$SHARD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

small_get() {  # url output
  local url="$1" out="$2"
  rm -f "$out.part"
  curl --fail --silent --show-error --location --retry 6 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --max-time 300 --max-filesize 1000000 --user-agent "$UA" \
    --output "$out.part" "$url"
  [[ -s "$out.part" ]] || { echo "FATAL: empty $url" >&2; exit 1; }
  mv "$out.part" "$out"
}

# 1. License and schema evidence, content-checked.
small_get "$BUCKET/README.md" "$DOWNLOAD_DIR/README.md"
small_get "$BUCKET/LICENSE" "$DOWNLOAD_DIR/LICENSE"
for needle in \
    "## CC-BY License" \
    "This work is licensed under the Creative Commons Attribution 4.0 International" \
    "*--- collected fields ---*" \
    "*--- synthesized fields ---*" \
    '| `disk_time`' \
    '| `file_offset`' \
    "Disk read time in seconds (0 for cache hit or write)"; do
  grep -qF -- "$needle" "$DOWNLOAD_DIR/README.md" || { echo "FATAL: bucket README lacks: $needle" >&2; exit 1; }
done
# disk_time must still be listed before the synthesized-fields marker.
python3 -I - "$DOWNLOAD_DIR/README.md" <<'PY'
import sys
t = open(sys.argv[1], encoding="utf-8").read()
c, s = t.index("--- collected fields ---"), t.index("--- synthesized fields ---")
for f in ("`disk_time`", "`file_offset`"):
    i = t.index("| " + f)
    if not (c < i < s):
        raise SystemExit(f"FATAL: {f} is no longer listed among the collected fields")
print("readme_validation=ok disk_time/file_offset are collected fields")
PY
head -n 1 "$DOWNLOAD_DIR/LICENSE" | grep -qx "Attribution 4.0 International" \
  || { echo "FATAL: LICENSE is not the CC BY 4.0 legal text" >&2; exit 1; }
grep -qF "Creative Commons Attribution 4.0 International Public License" "$DOWNLOAD_DIR/LICENSE" \
  || { echo "FATAL: LICENSE lacks the CC BY 4.0 public license title" >&2; exit 1; }
echo "license_validation=ok CC-BY-4.0 bytes=$(stat -c %s "$DOWNLOAD_DIR/LICENSE")"

# 2. Shards: whole objects only, resumable, generation-pinned.
check_shard() {  # file size md5_b64
  python3 -I "$RECIPE_DIR/scripts/check_shard.py" "$1" "$2" "$3"
}

n=0
total=0
while IFS=$'\t' read -r cluster day shard object size md5 gen; do
  [[ "$cluster" == cluster ]] && continue
  case "$cluster" in cluster1_16TB|cluster2_16TB) ;; *) echo "FATAL: unexpected cluster $cluster" >&2; exit 1 ;; esac
  out="$SHARD_DIR/${cluster}_${day}_${shard}.csv"
  if [[ -f "$out" ]] && check_shard "$out" "$size" "$md5" >/dev/null 2>&1; then
    echo "cache_hit $(basename "$out")"
  else
    rm -f "$out"
    have=$(stat -c %s "$out.part" 2>/dev/null || echo 0)
    if (( have > size )); then rm -f "$out.part"; fi
    echo "[$(date -Is)] fetch $object bytes=$size resume_from=$have"
    attempt=0
    until (( $(stat -c %s "$out.part" 2>/dev/null || echo 0) == size )) || curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
        -H "x-goog-if-generation-match: $gen" \
        --output "$out.part" "$BUCKET/$object"; do
      attempt=$((attempt + 1))
      (( attempt < 5 )) || { echo "FATAL: giving up on $object (generation $gen changed or source unreachable)" >&2; exit 1; }
      echo "retrying $object (attempt $attempt)"
      sleep 15
    done
    if ! check_shard "$out.part" "$size" "$md5"; then
      mv "$out.part" "$out.rejected"
      echo "FATAL: shard failed validation: $object" >&2
      exit 1
    fi
    mv "$out.part" "$out"
  fi
  n=$((n + 1))
  total=$((total + size))
done < "$SHARDS_TSV"
(( n == 62 )) || { echo "FATAL: expected 62 shards, got $n" >&2; exit 1; }
echo "shards_ok count=$n bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
