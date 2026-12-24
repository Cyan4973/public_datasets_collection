#!/usr/bin/env bash
# Range-download, from each of the 47 pinned GrandTour
# `<mission>/images/zed2i_depth_image.tar` files (HF revision af6b6dd6), three
# 512-aligned byte windows starting at 25 %, 50 % and 75 % of the tar size.
# Each window must contain one complete zed2i_depth_image/NNNNNN.png member
# (ustar header with valid checksum, pax header honoured); a 2 MiB window is
# widened to 8 MiB when it holds no complete member. Whole tars (1.3-7.8 GB
# each, 165.9 GB total) are never downloaded; expected ~296 MB.
#
#   1. re-validate the pinned revision: every tar's size + LFS sha256 (sources.tsv)
#   2. fetch windows (resumable per window: finished windows carry a .ok file)
#   3. semantic validation: member found, PNG chunk CRCs, IHDR 1920x1080
#      16-bit grayscale non-interlaced, inflated length; picks.tsv + sha256 ledger;
#      if picks_pinned.tsv exists, member names and sha256 must match it.
#
# The HF resolve URL redirects to a signed, expiring CDN URL: every request
# goes through the resolve URL with -L; the redirect target is never stored.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_grandtour_zed2i_stereo_depth_mm_u16"
HF_REPO="leggedrobotics/grand_tour_dataset"
REVISION="af6b6dd6f91696f8ec8c98134e195514834911b2"
SOURCES_TSV="$RECIPE_DIR/sources.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-grandtour-zed2i-depth/1.0"
WINDOW_LADDER="2097152 8388608"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR/windows" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

[ -s "$SOURCES_TSV" ] || { echo "FATAL: missing $SOURCES_TSV" >&2; exit 1; }

# 1) Pinned revision: every tar path must still carry the pinned size and LFS sha256.
python3 -I - "$SOURCES_TSV" "$DOWNLOAD_DIR/paths_info_request.json" <<'PY'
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
python3 -I - "$SOURCES_TSV" "$DOWNLOAD_DIR/paths_info.json" "$DOWNLOAD_DIR/hf_README.md" <<'PY'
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

# 2) Windows.
fetch_range() { # url start end_exclusive out
  local url="$1" start="$2" end="$3" out="$4"
  local want=$((end - start)) attempt
  rm -f "$out.part"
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

python3 -I "$RECIPE_DIR/scripts/windows.py" plan "$SOURCES_TSV" > "$DOWNLOAD_DIR/plan.tsv"
total=$(wc -l < "$DOWNLOAD_DIR/plan.tsv")
count=0
while IFS=$'\t' read -r mission frac tar_path tar_size offset; do
  count=$((count + 1))
  stem="$DOWNLOAD_DIR/windows/${mission}__p${frac}"
  if [ -s "$stem.ok" ] && [ -s "$stem.win" ]; then
    continue
  fi
  rm -f "$stem.ok"
  url="https://huggingface.co/datasets/$HF_REPO/resolve/$REVISION/$tar_path"
  ok=0
  for wl in $WINDOW_LADDER; do
    end=$((offset + wl))
    [ "$end" -le "$tar_size" ] || end="$tar_size"
    fetch_range "$url" "$offset" "$end" "$stem.win"
    rc=0
    python3 -I "$RECIPE_DIR/scripts/windows.py" check "$stem.win" > "$stem.member.json" || rc=$?
    if [ "$rc" = 0 ]; then
      printf '{"offset": %s, "length": %s}\n' "$offset" "$((end - offset))" > "$stem.ok"
      ok=1
      break
    elif [ "$rc" = 3 ]; then
      echo "widen: $mission p$frac had no complete member in $((end - offset)) bytes"
      rm -f "$stem.win" "$stem.member.json"
    else
      echo "FATAL: invalid depth member in $mission p$frac" >&2
      exit 1
    fi
  done
  [ "$ok" = 1 ] || { echo "FATAL: no complete depth member for $mission p$frac" >&2; exit 1; }
  echo "[$(date -Is)] window $count/$total $mission p$frac offset=$offset $(cut -c1-120 "$stem.member.json")"
done < "$DOWNLOAD_DIR/plan.tsv"

# 3) Semantic validation + ledger (+ pinned picks once recorded).
python3 -I "$RECIPE_DIR/scripts/windows.py" validate "$SOURCES_TSV" "$DOWNLOAD_DIR" "$RECIPE_DIR/picks_pinned.tsv"
du -sb "$DOWNLOAD_DIR" | awk '{print "download_dir_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
