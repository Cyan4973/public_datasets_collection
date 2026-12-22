#!/usr/bin/env bash
# Range-download, from each of 16 pinned GrandTour `hesai_points.tar` files
# (Hesai XT32 lidar, raw driver output), only:
#   - the middle 512-sweep chunk member of hesai_points/intensity,
#   - the two hesai_points/time chunk members covering the same sweeps,
#   - the single hesai_points/valid chunk member (valid point count per sweep).
# Whole tars (16 x 1.0-3.7 GB) are never downloaded.
#
#   1. re-validate the pinned revision: tar sizes + LFS sha256 (missions.tsv)
#   2. range-walk each tar's headers (~45 small GETs per tar, 4 tars in
#      parallel; resumable per mission) -> walk/<mission>.targets.json
#   3. range-fetch the selected chunk members (resumable per member)
#   4. semantic validation of every fetched member (tar name/size, .zarray
#      contracts, blosc decode, per-sweep padding contract, integral 0..255)
#
# The HF resolve URL redirects to a signed, expiring CDN URL: every request
# goes through the resolve URL with -L; the redirect target is never stored.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_grandtour_hesai_xt32_lidar_point_intensity_u8"
HF_REPO="leggedrobotics/grand_tour_dataset"
REVISION="af6b6dd6f91696f8ec8c98134e195514834911b2"
MISSIONS_TSV="$RECIPE_DIR/missions.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-grandtour-hesai-intensity/1.0"
WALK_PARALLEL="${WALK_PARALLEL:-4}"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR/ranges" "$DOWNLOAD_DIR/walk" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

[ -s "$MISSIONS_TSV" ] || { echo "FATAL: missing $MISSIONS_TSV" >&2; exit 1; }

# 1) Pinned revision: every selected tar path must still carry the pinned size and LFS sha256.
python3 -I - "$MISSIONS_TSV" "$DOWNLOAD_DIR/paths_info_request.json" <<'PY'
import csv, json, sys
rows = list(csv.DictReader(open(sys.argv[1]), delimiter="\t"))
json.dump({"paths": [r["tar_path"] for r in rows], "expand": False}, open(sys.argv[2], "w"))
print(f"pinned_tars={len(rows)}")
PY
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
  -X POST -H "Content-Type: application/json" --data @"$DOWNLOAD_DIR/paths_info_request.json" \
  --output "$DOWNLOAD_DIR/paths_info.json.part" \
  "https://huggingface.co/api/datasets/$HF_REPO/paths-info/$REVISION"
mv "$DOWNLOAD_DIR/paths_info.json.part" "$DOWNLOAD_DIR/paths_info.json"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 1000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/hf_README.md.part" \
  "https://huggingface.co/datasets/$HF_REPO/resolve/$REVISION/README.md"
mv "$DOWNLOAD_DIR/hf_README.md.part" "$DOWNLOAD_DIR/hf_README.md"
python3 -I - "$MISSIONS_TSV" "$DOWNLOAD_DIR/paths_info.json" "$DOWNLOAD_DIR/hf_README.md" <<'PY'
import csv, json, sys
rows = list(csv.DictReader(open(sys.argv[1]), delimiter="\t"))
info = {x["path"]: x for x in json.load(open(sys.argv[2]))}
for r in rows:
    it = info.get(r["tar_path"])
    if it is None:
        raise SystemExit(f"FATAL: {r['tar_path']} missing at pinned revision")
    if int(it["size"]) != int(r["tar_size"]) or (it.get("lfs") or {}).get("oid") != r["tar_lfs_sha256"]:
        raise SystemExit(f"FATAL: {r['tar_path']} size/LFS sha256 differ from pin")
if "GrandTour" not in open(sys.argv[3], encoding="utf-8").read():
    raise SystemExit("FATAL: HF README does not identify the GrandTour dataset")
print(f"revision_validation=ok tars={len(rows)}")
PY

# 2) Header walk, resumable per mission (a finished mission has targets.json or skip.json).
WALK_LIST="$DOWNLOAD_DIR/walk_todo.txt"
: > "$WALK_LIST"
tail -n +2 "$MISSIONS_TSV" | while IFS=$'\t' read -r mission tar_path tar_size tar_sha; do
  if [ -s "$DOWNLOAD_DIR/walk/$mission.targets.json" ] || [ -s "$DOWNLOAD_DIR/walk/$mission.skip.json" ]; then
    continue
  fi
  printf '%s\n%s\n%s\n' "$mission" "https://huggingface.co/datasets/$HF_REPO/resolve/$REVISION/$tar_path" "$tar_size" >> "$WALK_LIST"
done
todo=$(( $(wc -l < "$WALK_LIST") / 3 ))
echo "header walks to run: $todo (parallel=$WALK_PARALLEL)"
if [ "$todo" -gt 0 ]; then
  # sh -c: $0 = walker script, $1..$3 = mission, url, size (appended by xargs)
  tr '\n' '\0' < "$WALK_LIST" | WALK_OUT="$DOWNLOAD_DIR/walk" \
    xargs -0 -n 3 -P "$WALK_PARALLEL" \
    sh -c 'python3 -I "$0" "$1" "$2" "$3" "$WALK_OUT"' "$RECIPE_DIR/scripts/walk_members.py" || true
fi
# any mission whose parallel walk failed is re-run sequentially (failures are then fatal)
tail -n +2 "$MISSIONS_TSV" | while IFS=$'\t' read -r mission tar_path tar_size tar_sha; do
  if [ ! -s "$DOWNLOAD_DIR/walk/$mission.targets.json" ] && [ ! -s "$DOWNLOAD_DIR/walk/$mission.skip.json" ]; then
    echo "walk (sequential) $mission"
    python3 -I "$RECIPE_DIR/scripts/walk_members.py" "$mission" \
      "https://huggingface.co/datasets/$HF_REPO/resolve/$REVISION/$tar_path" "$tar_size" "$DOWNLOAD_DIR/walk"
  fi
done

# 3) Fetch each selected member [header_start, data_offset+size). Finished,
#    size-checked files are kept across re-runs.
python3 -I - "$MISSIONS_TSV" "$DOWNLOAD_DIR" > "$DOWNLOAD_DIR/fetch_list.tsv" <<'PY'
import csv, json, sys
from pathlib import Path
ddir = Path(sys.argv[2])
for r in csv.DictReader(open(sys.argv[1]), delimiter="\t"):
    tj = ddir / "walk" / f"{r['mission']}.targets.json"
    if not tj.exists():
        continue
    t = json.loads(tj.read_text())
    for m in t["members"]:
        out = f"{r['mission']}__{m['member'].replace('/', '~')}.tarrange"
        print(f"{r['tar_path']}\t{m['header_start']}\t{m['data_offset'] + m['size']}\t{out}")
PY

fetch_range() { # url start end_exclusive out
  local url="$1" start="$2" end="$3" out="$4"
  local want=$((end - start))
  if [ -s "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$want" ]; then return 0; fi
  rm -f "$out.part"
  local attempt
  for attempt in 1 2 3 4 5; do
    if curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 --max-filesize $((want + 4096)) \
        --user-agent "$UA" --range "$start-$((end - 1))" --output "$out.part" "$url" \
       && [ "$(wc -c < "$out.part" | tr -d ' ')" = "$want" ]; then
      mv "$out.part" "$out"
      return 0
    fi
    echo "retry $attempt for $out" >&2
    rm -f "$out.part"
    sleep $((5 * attempt))
  done
  echo "FATAL: could not fetch $url [$start,$end)" >&2
  return 1
}

count=0
total=$(wc -l < "$DOWNLOAD_DIR/fetch_list.tsv")
while IFS=$'\t' read -r tar_path start end out; do
  fetch_range "https://huggingface.co/datasets/$HF_REPO/resolve/$REVISION/$tar_path" "$start" "$end" \
    "$DOWNLOAD_DIR/ranges/$out"
  count=$((count + 1))
  echo "[$(date -Is)] fetched $count/$total $out ($((end - start)) bytes)"
done < "$DOWNLOAD_DIR/fetch_list.tsv"

# 4) Semantic validation + sha256 ledger.
python3 -I "$RECIPE_DIR/scripts/validate_download.py" "$MISSIONS_TSV" "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
