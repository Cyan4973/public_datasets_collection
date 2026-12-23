#!/usr/bin/env bash
# Documentation/maintenance step (not part of the acceptance path): re-resolve
# scripts/selection.tsv from the live archive. Fetches the last 1 MiB of the
# 9.6 GB supershear_transition.zip (zip64 EOCD + central directory) and a
# 32 KiB prefix of each of the 39 slip-rate members (to read vdat dims), about
# 2.3 MB in total, and prints the resolved selection to stdout.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="caltechdata_agajanian_lapusta_rsf_fault_slip_rate_f64"
URL="https://data.caltech.edu/records/0dxnv-ax608/files/supershear_transition.zip?download=1"
TOTAL=9600978323
WORK="$DATA_ROOT/filtered/$DATASET_ID/discover"
UA="openzl-public-datasets-caltechdata/1.0"
mkdir -p "$WORK/prefix"

# CaltechDATA answers with a 302 to a 60-second signed OSN S3 URL: every curl
# call starts from the data.caltech.edu URL so the signature is fresh.
curl -fsSL --user-agent "$UA" --retry 5 --retry-delay 5 --max-time 300 \
  -r "$((TOTAL - 1048576))-$((TOTAL - 1))" -o "$WORK/tail.bin" "$URL"
[ "$(stat -c %s "$WORK/tail.bin")" = 1048576 ] || { echo "FATAL: short tail" >&2; exit 1; }

python3 -I - "$RECIPE_DIR/scripts" "$WORK/tail.bin" "$TOTAL" > "$WORK/prefix_plan.tsv" <<'EOF'
import sys
sys.path.insert(0, sys.argv[1])
import zipcd
ents, _ = zipcd.parse_tail(open(sys.argv[2], "rb").read(), int(sys.argv[3]))
for g, c, k, e in zipcd.selected(ents):
    print(f"{g}__{c}__stn{k}\t{e['lho']}")
EOF

while IFS=$'\t' read -r stem lho; do
  curl -fsSL --user-agent "$UA" --retry 5 --retry-delay 5 --max-time 120 \
    -r "$lho-$((lho + 32767))" -o "$WORK/prefix/$stem.prefix" "$URL"
done < "$WORK/prefix_plan.tsv"

python3 -I "$RECIPE_DIR/scripts/discover.py" "$WORK/tail.bin" "$TOTAL" "$WORK/prefix"
