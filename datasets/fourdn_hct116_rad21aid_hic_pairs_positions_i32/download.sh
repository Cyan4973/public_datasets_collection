#!/usr/bin/env bash
# Download the 31 pinned 4DN DCIC (Hi-C pipeline v0.3.0, GRCh38) 'contact list-replicate'
# .pairs.gz files of the Casellas-lab RAD21-AID HCT-116 in situ Hi-C (MboI) series,
# one per experimental condition (the smallest file of each condition), from the
# anonymous 4DN open-data S3 bucket, plus the portal search JSON used to re-check the
# selection and the AWS Open Data registry entry carrying the 4DN data-use statement.
# Network I/O uses curl only; Python (-I) only parses local files.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fourdn_hct116_rad21aid_hic_pairs_positions_i32"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SCRIPTS="$RECIPE_DIR/scripts"
SELECTION="$SCRIPTS/selection.tsv"
UA="openzl-public-datasets-4dn/1.0"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/4dnucleome.yaml"
PORTAL_URL="https://data.4dnucleome.org/search/?type=FileProcessed&file_format.file_format=pairs&status=released&file_type=contact+list-replicate&track_and_facet_info.experimental_lab=Rafael+Casellas%2C+NIH&limit=all&sort=accession&format=json&field=accession&field=file_size&field=md5sum&field=open_data_url&field=track_and_facet_info&field=file_type&field=genome_assembly&field=status&field=quality_metric.Total+reads&field=experiments.accession"
EXPECTED_FILES=31
EXPECTED_BYTES=1093941618

mkdir -p "$DL/pairs" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

small_get() { # url out max_bytes [accept]
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 600 --max-filesize "$3" --user-agent "$UA" -H "Accept: ${4:-*/*}" \
    --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# ---- 1. data-use statement (AWS Open Data registry entry for 4DN) ----------------
small_get "$REGISTRY_URL" "$DL/4dnucleome.yaml" 200000
python3 -I - "$DL/4dnucleome.yaml" <<'PY'
import sys
t = open(sys.argv[1], encoding="utf-8").read()
need = ("License: External data users may freely download, analyze, and publish results "
        "based on any 4DN data provided here without restrictions.")
if need not in t or "arn:aws:s3:::4dn-open-data-public" not in t:
    raise SystemExit("4DN registry entry no longer carries the unrestricted data-use statement")
print("license_ok=1")
PY

# ---- 2. portal search JSON: pinned selection must still be released and unchanged --
small_get "$PORTAL_URL" "$DL/portal_casellas_replicate_pairs.json" 50000000 "application/json"
python3 -I "$SCRIPTS/select.py" check "$DL/portal_casellas_replicate_pairs.json" "$SELECTION"

# ---- 3. pinned pairs files ---------------------------------------------------------
n=0
total=0
while IFS=$'\t' read -r -u 3 acc slug cond rep exp size md5 reads url; do
  [ "$acc" = "accession" ] && continue
  n=$((n + 1))
  out="$DL/pairs/$acc.pairs.gz"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ] && [ -f "$out.md5ok" ] \
     && [ "$(cat "$out.md5ok")" = "$md5" ]; then
    echo "cache_hit $n/$EXPECTED_FILES $acc"
  else
    rm -f "$out" "$out.md5ok"
    echo "[$(date -Is)] $n/$EXPECTED_FILES $acc ($cond, $rep) bytes=$size"
    for attempt in 1 2 3 4 5 6; do
      have=0; [ -f "$out.part" ] && have=$(stat -c %s "$out.part")
      if [ "$have" -gt "$size" ]; then echo "part larger than pinned size; restarting"; rm -f "$out.part"; fi
      [ "$have" = "$size" ] && break
      curl --fail --location --silent --show-error -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize $((size + 1)) --user-agent "$UA" \
        --output "$out.part" "$url" || echo "curl exit $? (attempt $attempt); resuming"
    done
    have=0; [ -f "$out.part" ] && have=$(stat -c %s "$out.part")
    if [ "$have" != "$size" ]; then echo "FATAL: $acc size $have != pinned $size" >&2; exit 1; fi
    got="$(md5sum "$out.part" | cut -d' ' -f1)"
    if [ "$got" != "$md5" ]; then
      echo "FATAL: $acc md5 $got != portal $md5; removing partial" >&2
      rm -f "$out.part"
      exit 1
    fi
    # semantic check: BGZF container with EOF block, and a pairs v1.0 header
    python3 -I - "$SCRIPTS" "$out.part" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import pairs
pairs.check_bgzf_magic(sys.argv[2])
it = pairs.iter_lines(sys.argv[2])
first = next(it)
if not first.startswith(b"## pairs format v1.0"):
    raise SystemExit(f"not a pairs v1.0 file: {first[:60]!r}")
cols = None
for line in it:
    if not line.startswith(b"#"):
        break
    if line.startswith(b"#columns:"):
        cols = line
if cols != pairs.COLUMNS:
    raise SystemExit(f"unexpected #columns line: {cols!r}")
PY
    mv "$out.part" "$out"
    echo "$md5" > "$out.md5ok"
  fi
  total=$((total + size))
done 3< "$SELECTION"

if [ "$n" -ne "$EXPECTED_FILES" ] || [ "$total" -ne "$EXPECTED_BYTES" ]; then
  echo "FATAL: got $n files / $total bytes, expected $EXPECTED_FILES / $EXPECTED_BYTES" >&2
  exit 1
fi
echo "pairs_files=$n pairs_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
