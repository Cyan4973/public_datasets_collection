#!/usr/bin/env bash
# Fetch the KuaiRand-1K interaction logs (CC BY-SA 4.0) from the revision-pinned
# Hugging Face mirror numberbeat6/kuairand, validate exact sizes and hashes,
# and validate the CSV schema of every log file.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="kuairand_1k_feed_impression_time_ms_i64"
HF_REVISION="b86438794b71ac3ebb95d96e167f52d22edccda7"
BASE_URL="https://huggingface.co/datasets/numberbeat6/kuairand/resolve/$HF_REVISION"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-kuairand/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$HF_REVISION"

# name|bytes|hash_kind|hash   (hash_kind: sha256 = HF LFS oid; gitsha1 = git blob sha1)
RESOURCES=(
  "LICENSE|20138|gitsha1|539c039e1daab1bbf23d52452e1db7b5232412d8"
  "README.md|23998|gitsha1|d55274a9f4261d9a7459bd416f3f005b425d75d5"
  "log_random_4_22_to_5_08_1k.csv|3086015|gitsha1|1fddc8bc29850755b629bed532459a873b8aa9ba"
  "log_standard_4_08_to_4_21_1k.csv|373670312|sha256|355355897a84baa4df26b78b0271bb9a27b127a39cd7aa4a898cf86db0bc1810"
  "log_standard_4_22_to_5_08_1k.csv|492303531|sha256|548daf771e54e2b73086cc8e7c6f56787d44421f5026c2100421810e47ae9dd4"
)

check_hash() {
  local path="$1" kind="$2" expected="$3" actual
  if [ "$kind" = "sha256" ]; then
    actual="$(sha256sum "$path" | cut -d' ' -f1)"
  else
    actual="$(python3 -I -c '
import hashlib, sys
data = open(sys.argv[1], "rb").read()
print(hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest())' "$path")"
  fi
  [ "$actual" = "$expected" ]
}

for entry in "${RESOURCES[@]}"; do
  IFS='|' read -r name bytes kind hash <<< "$entry"
  out="$DOWNLOAD_DIR/$name"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$bytes" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit name=$name bytes=$bytes"
  else
    [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out" "$out.part"
    rm -f "$out"
    if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$bytes" ]; then
      rm -f "$out.part"
    fi
    echo "downloading name=$name expected_bytes=$bytes"
    curl --fail --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$out.part" "$BASE_URL/$name"
    got="$(stat -c %s "$out.part")"
    if [ "$got" != "$bytes" ]; then
      echo "FATAL: size mismatch for $name expected=$bytes actual=$got" >&2
      exit 1
    fi
    mv "$out.part" "$out"
  fi
  if ! check_hash "$out" "$kind" "$hash"; then
    echo "FATAL: $kind mismatch for $name; removing" >&2
    rm -f "$out"
    exit 1
  fi
  echo "validated name=$name bytes=$bytes $kind=$hash"
done

# Semantic validation: license identity, dataset identity, and log schema.
python3 -I - "$DOWNLOAD_DIR" <<'PY'
import sys
from pathlib import Path

root = Path(sys.argv[1])
license_text = (root / "LICENSE").read_text(encoding="utf-8")
if not license_text.lstrip().startswith("Attribution-ShareAlike 4.0 International"):
    raise SystemExit("LICENSE is not CC BY-SA 4.0")
readme = (root / "README.md").read_text(encoding="utf-8")
for needle in ("KuaiRand", "11,713,045", "time_ms", "CC%20BY--SA%204.0"):
    if needle not in readme:
        raise SystemExit(f"README lacks expected text {needle!r}")
header = ("user_id,video_id,date,hourmin,time_ms,is_click,is_like,is_follow,is_comment,"
          "is_forward,is_hate,long_view,play_time_ms,duration_ms,profile_stay_time,"
          "comment_stay_time,is_profile_enter,is_rand,tab")
for name in ("log_random_4_22_to_5_08_1k.csv", "log_standard_4_08_to_4_21_1k.csv",
             "log_standard_4_22_to_5_08_1k.csv"):
    with (root / name).open("rb") as fh:
        first = fh.readline().decode("ascii").rstrip("\r\n")
        second = fh.readline().decode("ascii").rstrip("\r\n")
    if first != header:
        raise SystemExit(f"{name}: unexpected header {first!r}")
    fields = second.split(",")
    if len(fields) != 19 or not all(f.lstrip("-").isdigit() for f in fields):
        raise SystemExit(f"{name}: first data row is not 19 integer fields: {second!r}")
    print(f"schema_ok name={name}")
print("license_ok=CC-BY-SA-4.0")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
