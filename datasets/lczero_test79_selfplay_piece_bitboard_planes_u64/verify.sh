#!/usr/bin/env bash
# Independently re-derive every sample from the tar prefixes (tarfile walker +
# full 104-plane unpack + regroup by plane and side_to_move) and byte-compare against the emitted
# samples/index; check floors, fill share, manifest counts and stray files.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="lczero_test79_selfplay_piece_bitboard_planes_u64"
STAMPS=(20220303-1217 20220322-0717 20220410-0120 20220429-1122)
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

read -r M_SAMPLES M_BYTES < <(python3 -I - "$RECIPE_DIR/manifest.toml" <<'PY'
import sys, tomllib
m = tomllib.load(open(sys.argv[1], "rb"))
prim = [s for s in m["series"] if s.get("role") == "primary"]
assert len(prim) == 1, "expected exactly one primary series"
print(prim[0]["sample_count"], prim[0]["total_size_bytes"])
PY
)

args=()
for s in "${STAMPS[@]}"; do
  f="$DOWNLOAD_DIR/training-run2-test79-$s.tar.prefix"
  [ -s "$f" ] || { echo "FATAL: missing $f" >&2; exit 1; }
  args+=(--prefix "$f")
done

python3 -I "$RECIPE_DIR/scripts/lc0_bitboards.py" verify \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --manifest-samples "$M_SAMPLES" --manifest-bytes "$M_BYTES" \
  "${args[@]}"

# no stray files in the sample tree
n_files="$(find "$DATA_ROOT/samples/$DATASET_ID" -type f | wc -l | tr -d ' ')"
[ "$n_files" = "$M_SAMPLES" ] || { echo "FATAL: sample tree has $n_files files, manifest says $M_SAMPLES" >&2; exit 1; }

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
