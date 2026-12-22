#!/usr/bin/env bash
# Range-fetch the per-frame, per-residue DSSP codes of all 25 trajectories
# (5 temperatures x 5 replicas) of 80 pinned mdCATH domains
# (compsciencelab/mdCATH on the Hugging Face hub, CC BY 4.0), without
# downloading any .h5 file whole (the 80 files total ~32 GB).
#
# Per domain this fetches, as HTTP byte ranges of the pinned revision:
#   * meta: the pinned HDF5 metadata ranges from meta_ranges.tsv (~20 ranges,
#     ~30 KB: superblock, group / dataset object headers, fractal heaps,
#     v2 B-trees), each SHA-256 pinned
#   * refs: the 25 contiguous dssp storage extents from trajectories.tsv
#     (numFrames x numResidues x 16-byte vlen references)
#   * gcol: the global heap collections those references point to.  Their
#     addresses are only known once the refs are local, so the loop below
#     re-plans after every pass: an unseen collection is first requested as
#     [addr, addr + 64 KiB); once its header is local, any remainder of its
#     declared size is requested on the next pass.  Bytes already held are
#     never requested again (collections are shared between neighbouring
#     trajectories).
# Expected traffic: ~16 B (refs) + ~25 B (heap objects) per DSSP code, about
# 2.9 GB for the ~70 M codes, plus ~2.4 MB metadata and ~2 MB of HF API JSON.
#
# Every range response must be HTTP 206 with the exact Content-Range and the
# exact length, and the resolver redirect must confirm the pinned revision
# (x-repo-commit) and the file's LFS sha256 (x-linked-etag).  Refs pieces are
# checked on arrival (every vlen length must be 1).  Finally every domain is
# re-walked from the local pieces only and every trajectory is decoded:
# every reference must resolve to a one-byte object of the DSSP alphabet.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="hf_mdcath_md_trajectory_dssp_secondary_structure_codes_u8"
REVISION="5e3ed8aec62b689e01751db16275fdcdbc39e47f"
HF_REPO="compsciencelab/mdCATH"
RESOLVE="https://huggingface.co/datasets/$HF_REPO/resolve/$REVISION"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/mdcath_dssp.py"
PINS=(--sources "$RECIPE_DIR/sources.tsv" --trajectories "$RECIPE_DIR/trajectories.tsv"
  --meta-ranges "$RECIPE_DIR/meta_ranges.tsv")
MAX_PASSES=12
PARALLEL="${PARALLEL:-6}"
UA="openzl-public-datasets-mdcath-dssp/1.0"

mkdir -p "$DOWNLOAD_DIR/tree" "$DOWNLOAD_DIR/pieces" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
CURL_COMMON=(--fail --silent --show-error --location --globoff
  --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30
  --speed-limit 1024 --speed-time 120 --user-agent "$UA")  # range jobs: scripts/fetch_job.sh

fetch_small() { # url output [headers]
  rm -f "$2.part"
  if [ -n "${3:-}" ]; then
    curl "${CURL_COMMON[@]}" --max-time 300 --max-filesize 20000000 \
      --dump-header "$3" --output "$2.part" "$1"
  else
    curl "${CURL_COMMON[@]}" --max-time 300 --max-filesize 20000000 --output "$2.part" "$1"
  fi
  mv "$2.part" "$2"
}

# --- 1. repository identity, card license, tree listing, selection ---------
fetch_small "https://huggingface.co/api/datasets/$HF_REPO/revision/$REVISION" "$DOWNLOAD_DIR/repo_revision.json"
rm -f "$DOWNLOAD_DIR"/tree/page_*.json
url="https://huggingface.co/api/datasets/$HF_REPO/tree/$REVISION/data?limit=1000"
page=0
while [ -n "$url" ]; do
  out="$DOWNLOAD_DIR/tree/page_$(printf '%02d' "$page").json"
  fetch_small "$url" "$out" "$out.headers"
  url="$(sed -n 's/^[Ll]ink: *<\([^>]*\)>; *rel="next".*/\1/p' "$out.headers" | tr -d '\r' | head -n 1)"
  rm -f "$out.headers"
  page=$((page + 1))
  if [ "$page" -gt 20 ]; then
    echo "FATAL: tree pagination did not terminate" >&2
    exit 1
  fi
done
echo "tree_pages=$page"
python3 -I "$PY" check-repo "${PINS[@]}" --repo-json "$DOWNLOAD_DIR/repo_revision.json" \
  --tree-dir "$DOWNLOAD_DIR/tree"

# --- 2. liveness: one-byte range GET of the first pinned file ----------------
first_path="$(awk -F'\t' 'NR == 2 {print $2}' "$RECIPE_DIR/sources.tsv")"
code="$(curl --silent --show-error --location --max-time 60 --range 0-0 --user-agent "$UA" \
  --output /dev/null --write-out '%{http_code}' "$RESOLVE/$first_path" || true)"
if [ "$code" != "206" ]; then
  echo "FATAL: liveness probe of $first_path returned HTTP $code (expected 206)" >&2
  exit 1
fi
echo "liveness=ok http=$code path=$first_path"

# --- 3. range fetches in re-planned passes -----------------------------------
# Jobs of one pass run PARALLEL at a time (scripts/fetch_job.sh via xargs);
# each worker validates its own response and appends one result line.
export PY RESOLVE UA
export RESULTS="$DOWNLOAD_DIR/results.txt"
jobs_file="$DOWNLOAD_DIR/jobs.tsv"
done_ok=0
: > "$RESULTS"
for pass in $(seq 1 "$MAX_PASSES"); do
  python3 -I "$PY" plan "${PINS[@]}" --downloads "$DOWNLOAD_DIR" --out "$jobs_file"
  pending="$(wc -l < "$jobs_file" | tr -d ' ')"
  if [ "$pending" = "0" ]; then
    echo "pieces complete before pass=$pass"
    done_ok=1
    break
  fi
  echo "[$(date -Is)] pass=$pass pending=$pending parallel=$PARALLEL"
  tr '\t' '\n' < "$jobs_file" | xargs -d '\n' -n 8 -P "$PARALLEL" bash "$RECIPE_DIR/scripts/fetch_job.sh" || true
  if grep -q '^fatal ' "$RESULTS"; then
    grep '^fatal ' "$RESULTS" | head -n 5 >&2
    echo "FATAL: semantically invalid dssp references (vlen length != 1)" >&2
    exit 1
  fi
  awk '$1 == "ok" {n++; b += $3} $1 == "reject" {r++}
       END {printf "  pass summary: ok_pieces=%d ok_bytes=%d rejected=%d (cumulative this run)\n", n, b, r}' "$RESULTS"
  grep '^reject ' "$RESULTS" | tail -n 3 || true
done
if [ "$done_ok" != 1 ]; then
  python3 -I "$PY" plan "${PINS[@]}" --downloads "$DOWNLOAD_DIR" --out "$jobs_file"
  if [ "$(wc -l < "$jobs_file" | tr -d ' ')" != "0" ]; then
    echo "FATAL: pieces still incomplete after $MAX_PASSES passes (re-run to resume)" >&2
    exit 1
  fi
fi
rm -f "$jobs_file"
fetched="$(awk '$1 == "ok" {b += $3} END {print b + 0}' "$RESULTS")"
rejected="$(awk '$1 == "reject" {r++} END {print r + 0}' "$RESULTS")"

# --- 4. semantic validation from local bytes only ----------------------------
python3 -I "$PY" check-downloads "${PINS[@]}" --downloads "$DOWNLOAD_DIR"

echo "download_summary fetched_this_run=$fetched rejected_responses=$rejected" \
  "download_dir_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
