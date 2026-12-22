#!/usr/bin/env bash
# Download the LLNL LAST Lassen Supercomputer Job Dataset tables needed for
# the per-job-node InfiniBand traffic counters (CC BY 4.0, LLNL-MI-861648):
#   - final_csm_allocation_node_history.csv  (Git LFS object, 715,091,060 B)
#   - final_csm_allocation_history_hashed.csv (Git LFS object, 361,768,711 B)
#     (only allocation_id -> begin_time is used, for month partitioning)
# plus the dataset README.md and LICENSE.md, and the two LFS pointer files
# whose oid/size must match the pins below. Network I/O is curl only; Python
# only validates what curl fetched. final_csm_step_history.csv (2 GB) is NOT
# downloaded.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="llnl_last_lassen_job_node_infiniband_traffic_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-llnl-last/1.0"

RAW="https://raw.githubusercontent.com/LLNL/LAST/main/Lassen-Supercomputer-Job-Dataset"
MEDIA="https://media.githubusercontent.com/media/LLNL/LAST/main/Lassen-Supercomputer-Job-Dataset"

NODE_NAME="final_csm_allocation_node_history.csv"
NODE_BYTES=715091060
NODE_SHA256="d521b564f16141296213bc2dba0382e36579f16a54c490252cf03d462aedeccc"
ALLOC_NAME="final_csm_allocation_history_hashed.csv"
ALLOC_BYTES=361768711
ALLOC_SHA256="8d2429f034f626ee052e50d11f77ff755191a0b480240842fb188c8a3bb7c190"

NODE_HEADER="allocation_id,node_name,shared,energy,gpfs_read,gpfs_write,ib_tx,ib_rx,power_cap,power_shifting_ratio,power_cap_hit,gpu_usage,gpu_energy,cpu_usage,memory_usage_max"
ALLOC_HEADER='"","allocation_id","primary_job_id","launch_node_name","isolated_cores","user_flags","system_flags","ssd_min","ssd_max","num_nodes","num_processors","num_gpus","projected_memory","type","job_type","hashed_user_id","hashed_user_group_id","begin_time","end_time","exit_status","job_submit_time","queue","requeue","time_limit","smt_mode","core_blink"'

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

small_get() {  # url output [extra curl args...]
  local url="$1" out="$2"
  shift 2
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 6 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
    --max-time 300 --user-agent "$UA" "$@" --output "$out.part" "$url" || return 1
  [[ -s "$out.part" ]] || return 1
  mv "$out.part" "$out"
}

need() {  # file fixed-string description
  grep -qF -- "$2" "$1" || { echo "FATAL: $(basename "$1") lacks $3" >&2; exit 1; }
}

size_ok() { [[ -f "$1" ]] && [[ "$(stat -c %s "$1")" == "$2" ]]; }

sha_ok() {  # path expected_sha
  local got
  got="$(sha256sum "$1" | cut -d' ' -f1)"
  echo "sha256 $(basename "$1") $got"
  [[ "$got" == "$2" ]]
}

# 1. License and description (dataset folder README.md + LICENSE.md).
small_get "$RAW/README.md" "$DOWNLOAD_DIR/README.md" --max-filesize 1000000
need "$DOWNLOAD_DIR/README.md" "Creative Commons Attribution 4.0 International Public License" "the CC BY 4.0 license statement"
need "$DOWNLOAD_DIR/README.md" "LLNL-MI-861648" "the release number"
need "$DOWNLOAD_DIR/README.md" "All identifying information has been stripped from this dataset." "the anonymization statement"
need "$DOWNLOAD_DIR/README.md" "$NODE_NAME" "the node-history table name"
small_get "$RAW/LICENSE.md" "$DOWNLOAD_DIR/LICENSE.md" --max-filesize 1000000
need "$DOWNLOAD_DIR/LICENSE.md" "Creative Commons Attribution 4.0 International Public License" "the CC BY 4.0 legal code title"
echo "license_validation=ok CC-BY-4.0 (README.md + LICENSE.md)"

# 2. LFS pointers on the main branch must still name the pinned objects.
for pair in "$NODE_NAME:$NODE_SHA256:$NODE_BYTES" "$ALLOC_NAME:$ALLOC_SHA256:$ALLOC_BYTES"; do
  IFS=: read -r name sha bytes <<<"$pair"
  ptr="$DOWNLOAD_DIR/$name.lfs_pointer"
  small_get "$RAW/$name" "$ptr" --max-filesize 4096
  need "$ptr" "version https://git-lfs.github.com/spec/v1" "the LFS pointer header"
  need "$ptr" "oid sha256:$sha" "the pinned LFS oid $sha"
  need "$ptr" "size $bytes" "the pinned LFS size $bytes"
  echo "lfs_pointer=ok $name oid=$sha size=$bytes"
done

# 3. The two LFS objects: resumable, stall-bounded, never --max-time.
fetch_big() {  # name bytes sha
  local name="$1" bytes="$2" sha="$3"
  local target="$DOWNLOAD_DIR/$name"
  if size_ok "$target" "$bytes" && sha_ok "$target" "$sha"; then
    echo "cache_hit $name"
    return 0
  fi
  if [[ -f "$target" ]]; then mv "$target" "$target.part"; fi
  local attempt=0 have
  while :; do
    have=$(stat -c %s "$target.part" 2>/dev/null || echo 0)
    if (( have >= bytes )); then
      if size_ok "$target.part" "$bytes" && sha_ok "$target.part" "$sha"; then
        break
      fi
      echo "discarding full-size or oversized .part of $name that fails size/sha256"
      rm -f "$target.part"
      have=0
    fi
    attempt=$((attempt + 1))
    if (( attempt > 30 )); then
      echo "FATAL: giving up on $name after 30 attempts" >&2
      exit 1
    fi
    echo "[$(date -Is)] fetch $name attempt=$attempt have=$have/$bytes"
    curl --fail --silent --show-error --location \
      --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$target.part" "$MEDIA/$name" \
      || { echo "curl exit $? for $name; retrying"; sleep 15; }
  done
  mv "$target.part" "$target"
  size_ok "$target" "$bytes" || { echo "FATAL: $name size mismatch" >&2; exit 1; }
  echo "checksum=ok $name bytes=$bytes sha256=$sha"
}

fetch_big "$NODE_NAME" "$NODE_BYTES" "$NODE_SHA256"
fetch_big "$ALLOC_NAME" "$ALLOC_BYTES" "$ALLOC_SHA256"

# 4. Semantic checks: exact headers, field counts, numeric ib columns and
#    allocation_id / begin_time span (2018-08 .. 2020-11).
python3 -I - "$DOWNLOAD_DIR/$NODE_NAME" "$NODE_HEADER" "$DOWNLOAD_DIR/$ALLOC_NAME" "$ALLOC_HEADER" <<'PY'
import csv
import re
import sys

node_path, node_header, alloc_path, alloc_header = sys.argv[1:5]

rows = 0
bad = 0
big = 0
with open(node_path, "r", encoding="utf-8", newline="") as fh:
    first = fh.readline().rstrip("\r\n")
    if first != node_header:
        raise SystemExit(f"FATAL: node history header {first!r}")
    last_id = None
    for line in fh:
        rows += 1
        parts = line.rstrip("\r\n").split(",")
        if len(parts) != 15:
            bad += 1
            continue
        if rows % 1000 == 1:
            last_id = int(parts[0])
            for v in (parts[6], parts[7]):
                if v not in ("", "NA"):
                    if int(v) >= 2**32:
                        big += 1
if rows < 5_000_000 or bad > rows * 1e-5:
    raise SystemExit(f"FATAL: node history rows={rows} malformed={bad}")
if big == 0:
    raise SystemExit("FATAL: no sampled ib counter above 2^32")
print(f"node_history_validation=ok rows={rows} malformed={bad} last_sampled_allocation_id={last_id}")

months = set()
n = 0
with open(alloc_path, "r", encoding="utf-8", newline="") as fh:
    reader = csv.reader(fh)
    header = next(reader)
    expect = next(csv.reader([alloc_header]))
    if header != expect:
        raise SystemExit(f"FATAL: allocation history header {header!r}")
    for row in reader:
        n += 1
        if n % 2000 == 1 and len(row) == 26:
            m = re.match(r"^(\d{4}-\d{2})-", row[17])
            if m:
                months.add(m.group(1))
ms = sorted(months)
if n < 1_000_000 or not ms or ms[0] > "2018-09" or ms[-1] < "2020-10":
    raise SystemExit(f"FATAL: allocation history rows={n} sampled months {ms[:1]}..{ms[-1:]}")
print(f"allocation_history_validation=ok rows={n} sampled_months={ms[0]}..{ms[-1]}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
