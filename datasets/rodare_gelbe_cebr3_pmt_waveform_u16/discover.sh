#!/usr/bin/env bash
# Discovery aid (NOT part of the acquisition path; download.sh does not call it).
# Documents how the 29 beam-on runs were chosen: streams a bounded 1 MiB
# prefix of every Active PMT3/Base6/CB4 run (77 runs, ~77 MB) and prints the
# pulse rate (>300 codes above median), paddle activity and underflow share
# of the leading chA.bin block. Survey of 2026-11-30: runs recorded on
# 2023-10-20 before 15:00 are beam-on from the first sample (50-1240 kcps
# when PaddleCount >= 2000); from the 15:15 run on (log note "first run DAQ
# => init beam") the leading block is beam-off (2-27 kcps).
# Usage: bash discover.sh /path/to/Data_table.xlsx  (writes to $DATA_DIR/scratch)
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ABS="$DATA_DIR" ;; *) DATA_ABS="$REPO_ROOT/$DATA_DIR" ;; esac
XLSX="${1:?usage: discover.sh Data_table.xlsx}"
OUT="$DATA_ABS/scratch/rodare_gelbe_cebr3_pmt_waveform_u16/survey"
mkdir -p "$OUT"
BUCKET="https://rodare.hzdr.de/api/files/843325d3-377a-44e5-97b5-5e0be0974e1f"
PY=(python3 -I "$RECIPE_DIR/scripts/rodare_cebr3.py")
"${PY[@]}" list-config --xlsx "$XLSX" | while IFS=$'\t' read -r run hv paddle gate source completed; do
  f="$OUT/$run.prefix"
  if [ ! -s "$f" ]; then
    set +o pipefail
    curl -sL --max-time 300 "$BUCKET/${run/+/%2B}.tar.gz" | head -c 1048576 > "$f"
    set -o pipefail
  fi
  printf 'HV=%s\tpaddle=%s\tgate=%s\tsource=%s\t' "$hv" "$paddle" "$gate" "$source"
  "${PY[@]}" survey --prefix "$f" --run "$run"
done
