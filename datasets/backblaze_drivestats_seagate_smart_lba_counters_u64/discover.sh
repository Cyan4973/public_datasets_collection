#!/usr/bin/env bash
# Re-derive scripts/members.tsv: for every quarterly Drive Stats zip covering
# FIRST..LAST, HEAD the zip size, range-GET the last 256 KiB (EOCD + central
# directory), pick the first-of-month CSV members (skipping __MACOSX/._*), and
# range-GET 1 KiB at each member's local header to pin the exact header length.
# Small metadata probes only (~25 MB total); no member payload is fetched.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FIRST="${FIRST:-2019-11}"
LAST="${LAST:-2026-09}"
PROBE="${PROBE:-/tmp/autocollect/backblaze_drivestats_seagate_smart_lba_counters_u64/probe}"
OUT="${OUT:-$RECIPE_DIR/scripts/members.tsv}"
BASE="https://f001.backblazeb2.com/file/Backblaze-Hard-Drive-Data"
mkdir -p "$PROBE"
: > "$PROBE/sizes.tsv"

mapfile -t QS < <(python3 -I - "$FIRST" "$LAST" <<'EOF'
import sys
fy, fm = map(int, sys.argv[1].split("-")); ly, lm = map(int, sys.argv[2].split("-"))
seen = []
y, m = fy, fm
while (y, m) <= (ly, lm):
    q = f"Q{(m - 1) // 3 + 1}_{y}"
    if q not in seen:
        seen.append(q); print(q)
    m += 1
    if m == 13:
        y, m = y + 1, 1
EOF
)

for q in "${QS[@]}"; do
  url="$BASE/data_${q}.zip"
  size="$(curl -fsSIL --max-time 60 "$url" | grep -i '^content-length:' | tail -n 1 | tr -d '\r' | awk '{print $2}')"
  [[ "$size" =~ ^[0-9]+$ && "$size" -gt 1000000 ]] || { echo "bad size for $q: '$size'" >&2; exit 1; }
  printf '%s\t%s\n' "$q" "$size" >> "$PROBE/sizes.tsv"
  if [[ ! -s "$PROBE/$q.tail" ]]; then
    curl -fsSL --max-time 120 --retry 5 -r "$((size - 262144))-$((size - 1))" -o "$PROBE/$q.tail" "$url"
  fi
  echo "$q size=$size"
done

python3 -I "$RECIPE_DIR/scripts/discover.py" select --probe "$PROBE" --first "$FIRST" --last "$LAST" |
while IFS=$'\t' read -r q date off; do
  f="$PROBE/${q}__${date}.lfh"
  if [[ ! -s "$f" ]]; then
    curl -fsSL --max-time 60 --retry 5 -r "${off}-$((off + 1023))" -o "$f" "$BASE/data_${q}.zip"
  fi
done

python3 -I "$RECIPE_DIR/scripts/discover.py" emit --probe "$PROBE" --first "$FIRST" --last "$LAST" --out "$OUT"
