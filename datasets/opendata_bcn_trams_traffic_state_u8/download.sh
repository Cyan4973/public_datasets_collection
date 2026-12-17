#!/usr/bin/env bash
# Download the 12 pinned calendar-2025 monthly TRAMS traffic-state CSVs from
# Open Data BCN (CC BY 4.0) and validate them semantically.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="opendata_bcn_trams_traffic_state_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-bcn-trams-download/1.0"
EXPECTED_FILES=12
EXPECTED_BYTES=535209084

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

command -v curl >/dev/null || { echo "FATAL: curl is required" >&2; exit 1; }

PLAN="$DOWNLOAD_DIR/download_plan.tsv"
printf 'month\tfilename\tsize_bytes\tsha256\tfirst_data\tlast_data\turl\n' > "$PLAN.tmp"

count=0
total=0
while IFS=$'\t' read -r month filename resource_id size_bytes last_modified url; do
  [[ "$month" != "month" ]] || continue
  target="$DOWNLOAD_DIR/$filename"
  if [[ -s "$target" && "$(stat -c %s "$target")" == "$size_bytes" ]]; then
    echo "cache_hit month=$month bytes=$size_bytes"
  else
    echo "fetch month=$month bytes=$size_bytes url=$url"
    attempt=0
    until curl --globoff --fail --silent --show-error --location \
        -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$target.part" "$url"; do
      attempt=$((attempt + 1))
      part_size=$(stat -c %s "$target.part" 2>/dev/null || echo 0)
      if (( part_size >= size_bytes )); then
        # A complete (or oversized) partial makes curl -C - fail with 416; stop retrying.
        break
      fi
      if (( attempt >= 5 )); then
        echo "FATAL: repeated curl failure for $filename" >&2
        exit 1
      fi
      echo "retry $attempt month=$month partial=$part_size"
      sleep 10
    done
    part_size=$(stat -c %s "$target.part" 2>/dev/null || echo 0)
    if (( part_size != size_bytes )); then
      echo "FATAL: size mismatch $filename expected=$size_bytes actual=$part_size" >&2
      mv "$target.part" "$target.bad" 2>/dev/null || true
      exit 1
    fi
    mv "$target.part" "$target"
  fi
  actual="$(stat -c %s "$target")"
  if [[ "$actual" != "$size_bytes" ]]; then
    echo "FATAL: size mismatch $filename expected=$size_bytes actual=$actual" >&2
    mv "$target" "$target.bad"
    exit 1
  fi
  # Semantic validation: exact header, LF-terminated, first and last data rows
  # parse as idTram,YYYYMMDDhhmmss,code(0-6),code(0-6) with timestamps inside
  # the file's month (allowing the first minutes of the next month).
  if ! range="$(python3 -I -B - "$target" "$month" <<'PY'
import re, sys
path, month = sys.argv[1], sys.argv[2]
ym = month.replace("_", "")
row = re.compile(rb"[1-9][0-9]{0,4},(\d{14}),[0-6],[0-6]")
with open(path, "rb") as f:
    head = f.read(4096)
    f.seek(-4096, 2)
    tail = f.read()
lines = head.split(b"\n")
if lines[0] != b"idTram,data,estatActual,estatPrevist":
    sys.exit(f"bad header {lines[0][:80]!r}")
if not tail.endswith(b"\n"):
    sys.exit("file does not end with LF (truncated?)")
last_line = tail.split(b"\n")[-2]
first = row.fullmatch(lines[1])
last = row.fullmatch(last_line)
if not first or not last:
    sys.exit(f"bad first/last row {lines[1]!r} / {last_line!r}")
f_ts, l_ts = first.group(1).decode(), last.group(1).decode()
y, m = int(ym[:4]), int(ym[4:])
nxt = f"{y + (m == 12):04d}{(m % 12) + 1:02d}"
if not f_ts.startswith(ym):
    sys.exit(f"first timestamp {f_ts} not in {ym}")
if not (l_ts.startswith(ym) or (l_ts.startswith(nxt) and l_ts[6:8] == "01")):
    sys.exit(f"last timestamp {l_ts} not in {ym}")
if l_ts < f_ts:
    sys.exit(f"last timestamp {l_ts} before first {f_ts}")
print(f_ts, l_ts)
PY
  )"; then
    echo "FATAL: semantic validation failed for $filename" >&2
    mv "$target" "$target.bad"
    exit 1
  fi
  read -r first_ts last_ts <<<"$range"
  sha="$(sha256sum "$target" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$month" "$filename" "$size_bytes" "$sha" "$first_ts" "$last_ts" "$url" >> "$PLAN.tmp"
  echo "ok month=$month first=$first_ts last=$last_ts sha256=$sha"
  count=$((count + 1))
  total=$((total + size_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" == "$EXPECTED_FILES" ]] || { echo "FATAL: expected $EXPECTED_FILES files, got $count" >&2; exit 1; }
[[ "$total" == "$EXPECTED_BYTES" ]] || { echo "FATAL: expected $EXPECTED_BYTES bytes, got $total" >&2; exit 1; }
mv "$PLAN.tmp" "$PLAN"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
