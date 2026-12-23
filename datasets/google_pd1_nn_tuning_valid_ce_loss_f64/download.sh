#!/usr/bin/env bash
# Fetch the four PD1 JSON Lines result files plus README/LICENSE from the
# public, anonymous Google Research GCS bucket (gs://gresearch/pint/pd1/).
# pd1.tar.gz is NOT fetched: it duplicates the four .jsonl.gz files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="google_pd1_nn_tuning_valid_ce_loss_f64"
BASE="${PD1_BASE_URL:-https://storage.googleapis.com/gresearch/pint/pd1}"
DL="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-pd1/1.0"
mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE"

# name size md5 (md5 = GCS object md5Hash, generation 2021-12-13 / 2022-05-10)
RESOURCES="
README.txt 5378 d157bce25c67f491b93e7b33db5e025e
LICENSE 18657 2ab724713fdaf49e4523c4503bfd068d
pd1_matched_phase0_results.jsonl.gz 10275737 6bf67a2fe77838eba7ceb626755097b4
pd1_matched_phase1_results.jsonl.gz 39950099 cb0376fff1d26ec6cd6d60b587350ce0
pd1_unmatched_phase0_results.jsonl.gz 14839759 ea131a588e0381ef48e078837008a2d5
pd1_unmatched_phase1_results.jsonl.gz 179250974 c976e52a132bacb0b87efe98017aff92
"

check_file() {
  local path="$1" size="$2" md5="$3"
  [ -f "$path" ] || return 1
  [ "$(wc -c < "$path" | tr -d ' ')" = "$size" ] || return 1
  printf '%s  %s\n' "$md5" "$path" | md5sum --check --status
}

while read -r name size md5; do
  [ -n "$name" ] || continue
  out="$DL/$name"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$out" "$out.part"; fi
  if check_file "$out" "$size" "$md5"; then
    echo "cache_hit $name bytes=$size"
    continue
  fi
  rm -f "$out"
  # A complete-but-corrupt .part would make -C - fail with 416; drop it.
  if [ -f "$out.part" ] && [ "$(wc -c < "$out.part" | tr -d ' ')" -ge "$size" ]; then rm -f "$out.part"; fi
  echo "fetch $name expected_bytes=$size"
  curl --fail --location --silent --show-error -C - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$out.part" "$BASE/$name"
  mv "$out.part" "$out"
  if ! check_file "$out" "$size" "$md5"; then
    echo "FATAL: size/md5 mismatch for $name (got $(wc -c < "$out") bytes)" >&2
    rm -f "$out"
    exit 1
  fi
  echo "ok $name bytes=$size md5=$md5"
done <<< "$RESOURCES"

# Semantic checks: license grant, gzip integrity, JSON Lines schema.
grep -q "licensed under the CC-BY 4.0 license" "$DL/README.txt" || { echo "FATAL: README lacks CC-BY 4.0 grant" >&2; exit 1; }
head -1 "$DL/LICENSE" | grep -q "Attribution 4.0 International" || { echo "FATAL: LICENSE is not CC BY 4.0 legal code" >&2; exit 1; }
for f in "$DL"/pd1_*_results.jsonl.gz; do
  gzip -t "$f" || { echo "FATAL: gzip integrity failure $f" >&2; exit 1; }
done
python3 -I - "$DL" <<'PY'
import gzip, json, sys, pathlib
need = {"trial_dir", "status", "study_group", "study_dir", "global_step",
        "valid/ce_loss", "valid/error_rate", "valid/denominator"}
for p in sorted(pathlib.Path(sys.argv[1]).glob("pd1_*_results.jsonl.gz")):
    with gzip.open(p, "rb") as f:
        rows = 0
        for line in f:
            r = json.loads(line)
            miss = need - set(r)
            if miss:
                raise SystemExit(f"FATAL: {p.name} row missing {sorted(miss)}")
            rows += 1
            if rows >= 20:
                break
    if rows == 0:
        raise SystemExit(f"FATAL: {p.name} has no rows")
    print(f"schema_ok {p.name} first_rows_checked={rows}")
PY
echo "[$(date -Is)] download done dataset=$DATASET_ID"
