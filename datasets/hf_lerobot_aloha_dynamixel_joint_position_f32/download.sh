#!/usr/bin/env bash
# Download the pinned data parquet (no videos) and metadata of 20 real-robot
# ALOHA LeRobot v3.0 datasets (lerobot/aloha_static_*, lerobot/aloha_mobile_*)
# from Hugging Face, each at a pinned commit.
# Validates per repository: revision sha, not gated/private, cardData license
# equal to the pinned one (mit / apache-2.0), dataset-card license line, sha256
# of info.json / stats.json / README.md / meta/episodes parquet, and for the
# data parquet its size, sha256 (Git-LFS oid), PAR1 magic, footer row count and
# observation.state schema.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_lerobot_aloha_dynamixel_joint_position_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REPOS_TSV="$RECIPE_DIR/repos.tsv"
PARTS_TSV="$RECIPE_DIR/parts.tsv"
UA="openzl-public-datasets-lerobot-aloha/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch_small() {  # url dest maxbytes
  if [ -s "$2" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then return 0; fi
  mkdir -p "$(dirname "$2")"
  rm -f "$2.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize "$3" --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

check_sha() {  # path sha256 -> 0 if matches
  [ -f "$1" ] && [ "$(sha256sum "$1" | cut -d' ' -f1)" = "$2" ]
}

fetch_pinned() {  # url dest sha256 maxbytes
  if ! check_sha "$2" "$3"; then
    rm -f "$2"
    fetch_small "$1" "$2" "$4"
    if ! check_sha "$2" "$3"; then
      rm -f "$2"
      echo "ERROR: $2 sha256 differs from the pinned $3" >&2
      exit 1
    fi
  fi
}

# ---------------------------------------------------------------- metadata --
while IFS=$'\t' read -r task repo rev setup lic eps frames eff info_sha info_b stats_sha stats_b readme_sha readme_b ep_sha ep_b; do
  case "$task" in ''|'#'*) continue ;; esac
  dir="$DOWNLOAD_DIR/$task"
  base="https://huggingface.co/datasets/$repo/resolve/$rev"
  rm -f "$dir/api_revision.json"  # always re-check license / gating at the pinned revision
  fetch_small "https://huggingface.co/api/datasets/$repo/revision/$rev" "$dir/api_revision.json" 20000000
  fetch_pinned "$base/meta/info.json" "$dir/meta/info.json" "$info_sha" 1000000
  fetch_pinned "$base/meta/stats.json" "$dir/meta/stats.json" "$stats_sha" 1000000
  fetch_pinned "$base/README.md" "$dir/README.md" "$readme_sha" 1000000
  fetch_pinned "$base/meta/episodes/chunk-000/file-000.parquet" \
    "$dir/meta/episodes/chunk-000/file-000.parquet" "$ep_sha" 10000000
  python3 -I - "$dir/api_revision.json" "$dir/README.md" "$rev" "$task" "$lic" "$PARTS_TSV" <<'PY'
import json, sys
api_path, card_path, rev, task, lic, parts_tsv = sys.argv[1:7]
d = json.load(open(api_path, encoding="utf-8"))
if d.get("sha") != rev:
    raise SystemExit(f"{task}: revision mismatch {d.get('sha')!r}")
if d.get("private") or d.get("gated") not in (False, None):
    raise SystemExit(f"{task}: dataset is private or gated")
got = str((d.get("cardData") or {}).get("license")).lower()
if got != lic or lic not in ("mit", "apache-2.0"):
    raise SystemExit(f"{task}: cardData license {got!r} != pinned {lic!r}")
names = {s.get("rfilename") for s in d.get("siblings", [])}
need = {"meta/info.json", "meta/stats.json", "README.md", "meta/episodes/chunk-000/file-000.parquet"}
for line in open(parts_tsv, encoding="utf-8"):
    f = line.rstrip("\n").split("\t")
    if not line.startswith("#") and line.strip() and f[0] == task:
        need.add(f[1])
missing = sorted(need - names)
if missing:
    raise SystemExit(f"{task}: pinned files missing from revision listing: {missing}")
card = open(card_path, encoding="utf-8").read()
if f"license: {lic}" not in card:
    raise SystemExit(f"{task}: dataset card no longer states license: {lic}")
print(f"metadata_validation=ok task={task} rev={rev} license={lic} gated=False")
PY
done < "$REPOS_TSV"

# ----------------------------------------------------------- data parquets --
validate_part() {  # path size sha rows
  python3 -I - "$RECIPE_DIR/scripts" "$1" "$2" "$3" "$4" <<'PY'
import hashlib, os, struct, sys
sys.path.insert(0, sys.argv[1])
import minipq
path, size, sha, rows = sys.argv[2], int(sys.argv[3]), sys.argv[4], int(sys.argv[5])
actual = os.path.getsize(path)
if actual != size:
    raise SystemExit(f"{path}: size {actual} != {size}")
h = hashlib.sha256()
with open(path, "rb") as fh:
    if fh.read(4) != b"PAR1":
        raise SystemExit(f"{path}: not a parquet file (no leading PAR1)")
    fh.seek(0)
    while block := fh.read(16 << 20):
        h.update(block)
    if h.hexdigest() != sha:
        raise SystemExit(f"{path}: sha256 {h.hexdigest()} != {sha}")
    fh.seek(size - 8)
    meta_len = struct.unpack("<I", fh.read(4))[0]
    fh.seek(size - 8 - meta_len)
    tail = fh.read()
meta, _ = minipq.read_footer(tail, size)
leaves = minipq.schema_leaves(meta)
st = leaves.get("observation.state.list.element")
if not st or (st["type"], st["max_def"], st["max_rep"]) != (4, 3, 1) or meta[3] != rows:
    raise SystemExit(f"{path}: unexpected parquet schema/rows {sorted(leaves)} {meta[3]}")
print(f"part_validation=ok {path.rsplit('/downloads/', 1)[-1]} bytes={size} rows={rows}")
PY
}

total=0
while IFS=$'\t' read -r task rel size sha rows; do
  case "$task" in ''|'#'*) continue ;; esac
  repo_line="$(awk -F'\t' -v t="$task" '$1 == t' "$REPOS_TSV")"
  repo="$(cut -f2 <<<"$repo_line")"
  rev="$(cut -f3 <<<"$repo_line")"
  dest="$DOWNLOAD_DIR/$task/$rel"
  mkdir -p "$(dirname "$dest")"
  total=$((total + size))
  if [ -s "$dest" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if validate_part "$dest" "$size" "$sha" "$rows"; then
      echo "cache_hit $task/$rel"
      continue
    fi
    echo "cached $task/$rel failed validation; re-downloading"
    rm -f "$dest"
  fi
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$dest" "$dest.part"
  if [ -f "$dest.part" ] && [ "$(wc -c < "$dest.part")" -gt "$size" ]; then rm -f "$dest.part"; fi
  echo "[$(date -Is)] fetching $task/$rel ($size bytes)"
  curl --fail --location --silent --show-error -C - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$dest.part" \
    "https://huggingface.co/datasets/$repo/resolve/$rev/$rel"
  if ! validate_part "$dest.part" "$size" "$sha" "$rows"; then
    rm -f "$dest.part"
    echo "ERROR: $task/$rel failed validation; partial removed" >&2
    exit 1
  fi
  mv "$dest.part" "$dest"
done < "$PARTS_TSV"

echo "[$(date -Is)] download done dataset=$DATASET_ID data_parquet_bytes=$total"
