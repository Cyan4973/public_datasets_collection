#!/usr/bin/env bash
# Download the NREL Eagle supercomputer job trace (OEDI submission 5860,
# CC BY 4.0): one pinned bzip2 CSV (115,605,724 bytes) plus the field README
# and the submission page that carries the license statement. Network I/O is
# curl only; Python only validates what curl fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nrel_oedi_eagle_hpc_job_wallclock_runtime_s_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-nrel-eagle/1.0"

BASE="https://data.openei.org/files/5860"
PAGE_URL="https://data.openei.org/submissions/5860"
CSV_NAME="eagle_data.csv.bz2"
CSV_BYTES=115605724
# sha256 of eagle_data.csv.bz2 (Last-Modified 2023-06-13 19:55:03 GMT,
# ETag "6e400dc-5fe08360d9ea8"). The publisher does not publish a checksum;
# when empty the first successful fetch prints it for pinning.
CSV_SHA256="bbe92544cd1de97d000bd550adc2083848407f55b1ce23c77faa4f0c8325a456"
HEADER="job_id,user,account,partition,qos,wallclock_req,nodes_req,processors_req,gpus_req,mem_req,submit_time,start_time,end_time,run_time,state,name,work_dir,submit_line"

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

sha_check() {  # path -> 0 if matches pin (or no pin)
  local got
  got="$(sha256sum "$1" | cut -d' ' -f1)"
  echo "sha256 $CSV_NAME $got"
  if [[ -n "$CSV_SHA256" && "$got" != "$CSV_SHA256" ]]; then
    echo "sha256 mismatch: expected $CSV_SHA256"
    return 1
  fi
  return 0
}

# 1. Submission page (license + description) and field README.
small_get "$PAGE_URL" "$DOWNLOAD_DIR/submission_5860.html" --max-filesize 5000000
need "$DOWNLOAD_DIR/submission_5860.html" '"license": "https://creativecommons.org/licenses/by/4.0/"' "the CC BY 4.0 JSON-LD license"
need "$DOWNLOAD_DIR/submission_5860.html" "NREL Eagle supercomputer jobs" "the dataset title"
need "$DOWNLOAD_DIR/submission_5860.html" "$CSV_NAME" "a link to $CSV_NAME"
need "$DOWNLOAD_DIR/submission_5860.html" "sufficiently anonymized" "the anonymization statement"
echo "license_validation=ok CC-BY-4.0 (submission page JSON-LD)"

small_get "$BASE/READ_ME.txt" "$DOWNLOAD_DIR/READ_ME.txt" --max-filesize 100000
need "$DOWNLOAD_DIR/READ_ME.txt" "wallclock_req (seconds)" "the wallclock_req unit"
need "$DOWNLOAD_DIR/READ_ME.txt" "run_time (seconds)" "the run_time unit"
need "$DOWNLOAD_DIR/READ_ME.txt" "state: the state of the job" "the state field"
echo "readme_validation=ok"

# 2. The CSV archive: resumable, stall-bounded, never --max-time.
target="$DOWNLOAD_DIR/$CSV_NAME"
if size_ok "$target" "$CSV_BYTES" && sha_check "$target"; then
  echo "cache_hit $CSV_NAME"
else
  if [[ -f "$target" ]]; then mv "$target" "$target.part"; fi
  attempt=0
  while :; do
    have=$(stat -c %s "$target.part" 2>/dev/null || echo 0)
    if (( have >= CSV_BYTES )); then
      if size_ok "$target.part" "$CSV_BYTES" && sha_check "$target.part"; then
        break
      fi
      echo "discarding full-size or oversized .part that fails size/sha256"
      rm -f "$target.part"
      have=0
    fi
    attempt=$((attempt + 1))
    if (( attempt > 20 )); then
      echo "FATAL: giving up on $CSV_NAME after 20 attempts" >&2
      exit 1
    fi
    echo "[$(date -Is)] fetch attempt=$attempt have=$have/$CSV_BYTES"
    curl --fail --silent --show-error --location \
      --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$target.part" "$BASE/$CSV_NAME" \
      || { echo "curl exit $? for $CSV_NAME; retrying"; sleep 10; }
  done
  mv "$target.part" "$target"
fi
size_ok "$target" "$CSV_BYTES" || { echo "FATAL: $CSV_NAME size mismatch" >&2; exit 1; }
sha_check "$target" || { echo "FATAL: $CSV_NAME sha256 mismatch" >&2; exit 1; }
echo "archive_checksum=ok bytes=$CSV_BYTES pinned=${CSV_SHA256:-none-yet}"

# 3. Semantic check: decode the whole bzip2 stream (CRC-checked), require the
#    documented 18-column header, ~11M+ job rows, and submit months spanning
#    2018-11 .. 2023-02.
python3 -I - "$target" "$HEADER" <<'PY'
import bz2
import sys

path, header = sys.argv[1], sys.argv[2]
rows = 0
first = None
months = set()
with bz2.open(path, "rt", encoding="utf-8", newline="") as fh:
    first = fh.readline().rstrip("\r\n")
    if first != header:
        raise SystemExit(f"FATAL: unexpected header {first!r}")
    for line in fh:
        rows += 1
        if rows % 50000 == 1:
            parts = line.split(",")
            if len(parts) >= 11:
                months.add(parts[10][:7])
if rows < 11_000_000:
    raise SystemExit(f"FATAL: only {rows} data rows (expected 11M+)")
ms = sorted(m for m in months if len(m) == 7)
if not ms or ms[0] > "2018-12" or ms[-1] < "2023-01":
    raise SystemExit(f"FATAL: sampled submit months {ms[:1]}..{ms[-1:]} outside 2018-11..2023-02")
print(f"csv_validation=ok data_rows={rows} sampled_months={ms[0]}..{ms[-1]}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
