#!/usr/bin/env bash
# Download the inputs of hf_kirkhaskell_reskin_mlx90393_bz_field_codes_i16 from
# the Hugging Face dataset KirkHaskell/magnetic-skin-presses, pinned to commit
# 4eb9025bee6499a2250af8541038adb2b74da5c4:
#   1. README.md (dataset card; license front matter "license: cc-by-4.0"),
#      runs.csv and skins.json, each pinned by size + sha256;
#   2. the paged HF tree listing of collect/ at that commit, checked against
#      every row of scripts/runs.tsv (size + LFS sha256 or git blob sha1);
#   3. for the 49 runs with status "included" in scripts/runs.tsv:
#      collect/<run>/session.json and collect/<run>/samples.csv, each checked
#      for size and hash, plus a semantic CSV check (header, 2.42 uT lattice of
#      the first rows, complete final line).
# About 1.50 GB. curl -C - resumes .part files; stall-based limits, no --max-time
# on the big transfers. Python only inspects local files.
set -euo pipefail

DATASET_ID="hf_kirkhaskell_reskin_mlx90393_bz_field_codes_i16"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REV="4eb9025bee6499a2250af8541038adb2b74da5c4"
REPO="KirkHaskell/magnetic-skin-presses"
BASE="https://huggingface.co/datasets/$REPO/resolve/$REV"
TREE_URL="https://huggingface.co/api/datasets/$REPO/tree/$REV/collect?recursive=true&expand=true"
UA="openzl-public-datasets-collection/1.0 ($DATASET_ID)"
RUNS_TSV="$RECIPE_DIR/scripts/runs.tsv"
PY="$RECIPE_DIR/scripts/reskin.py"

mkdir -p "$DL/collect" "$DL/tree" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT rev=$REV"

# Liveness: one-byte range GET on the first pinned file.
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$BASE/collect/20261119_005837/samples.csv"

# 1. Small pinned top-level files.
fetch_small() { # name bytes sha256
  local name="$1" bytes="$2" sha="$3" dest="$DL/$1"
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" = "$bytes" ] \
     && printf '%s  %s\n' "$sha" "$dest" | sha256sum --check --status; then
    echo "cache_hit $name"; return 0
  fi
  curl --fail --silent --show-error --location --retry 6 --retry-delay 5 --retry-all-errors \
    --max-time 120 --max-filesize 1000000 --user-agent "$UA" --output "$dest.part" "$BASE/$name"
  if [ "$(stat -c %s "$dest.part")" != "$bytes" ] \
     || ! printf '%s  %s\n' "$sha" "$dest.part" | sha256sum --check --status; then
    echo "FATAL: $name size/sha256 differs from the pinned value" >&2; exit 1
  fi
  mv "$dest.part" "$dest"
  echo "fetched $name bytes=$bytes"
}
fetch_small README.md 2601 a97cd32e26c64ea2db0d564c2bd3ec8ee9f7488abafa1f3358c85429cc95df12
fetch_small runs.csv 5162 187751dd12c7ca10a9889cf155cded1f5a64050952a65fd8996c8bba440cc3f9
fetch_small skins.json 26442 7cda74b673eb9e10e2fa85089a421d34f47e34d11dac0058585bd6d6c1e632f8
grep -qx "license: cc-by-4.0" "$DL/README.md" || { echo "FATAL: README lacks 'license: cc-by-4.0'" >&2; exit 1; }
grep -q "CC BY 4.0" "$DL/README.md" || { echo "FATAL: README lacks the CC BY 4.0 license section" >&2; exit 1; }
echo "license_validation=ok cc-by-4.0"

# 2. Paged tree listing (Link: rel="next" cursor pagination, 50 entries per page).
rm -f "$DL/tree"/tree_page_*.json
url="$TREE_URL"; page=0
while [ -n "$url" ]; do
  page=$((page + 1))
  if [ "$page" -gt 20 ]; then echo "FATAL: tree pagination did not terminate" >&2; exit 1; fi
  pfile="$DL/tree/tree_page_$(printf '%03d' "$page").json"
  curl --fail --silent --show-error --location --retry 6 --retry-delay 5 --retry-all-errors \
    --max-time 120 --max-filesize 2000000 --user-agent "$UA" \
    --dump-header "$pfile.hdr" --output "$pfile" "$url"
  url="$(grep -i '^link:' "$pfile.hdr" | sed -n 's/.*<\([^>]*\)>; *rel="next".*/\1/p' | tr -d '\r' | tail -n 1 || true)"
  rm -f "$pfile.hdr"
done
python3 -I -B "$PY" check-tree --tree-dir "$DL/tree" --runs "$RUNS_TSV"

# 3. Per-run files.
fetch_big() { # url dest bytes kind hash
  local url="$1" dest="$2" bytes="$3" kind="$4" hash="$5" attempt=0 have
  while :; do
    have=0; [ -f "$dest.part" ] && have="$(stat -c %s "$dest.part")"
    if [ "$have" -gt "$bytes" ]; then echo "overlong $dest.part; restarting"; rm -f "$dest.part"; have=0; fi
    [ "$have" = "$bytes" ] && break
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 30 ]; then echo "FATAL: giving up on $url after 30 attempts" >&2; exit 1; fi
    echo "[$(date -Is)] fetch $(basename "$(dirname "$dest")")/$(basename "$dest") have=$have/$bytes attempt=$attempt"
    curl --fail --silent --show-error --location -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      --output "$dest.part" "$url" || { echo "curl rc=$? (will resume)"; sleep 10; }
  done
  if ! python3 -I -B "$PY" check-file --path "$dest.part" --size "$bytes" --kind "$kind" --hash "$hash"; then
    mv -f "$dest.part" "$dest.invalid"
    echo "FATAL: $url failed the size/hash check (kept as .invalid)" >&2; exit 1
  fi
  mv "$dest.part" "$dest"
}

n=0; total=0
while IFS=$'\t' read -r run_id skin sheet status csv_bytes csv_kind csv_hash sess_bytes sess_sha1; do
  case "$run_id" in ''|'#'*) continue ;; esac
  [ "$status" = "included" ] || { echo "skip $run_id skin=$skin ($status)"; continue; }
  rd="$DL/collect/$run_id"; mkdir -p "$rd"

  sess="$rd/session.json"
  if [ -f "$sess" ] && python3 -I -B "$PY" check-file --path "$sess" --size "$sess_bytes" \
       --kind git_blob_sha1 --hash "$sess_sha1" 2>/dev/null; then :; else
    rm -f "$sess"; fetch_big "$BASE/collect/$run_id/session.json" "$sess" "$sess_bytes" git_blob_sha1 "$sess_sha1"
  fi
  python3 -I -B "$PY" check-session --path "$sess" --skin "$skin" --sheet "$sheet" \
    || { echo "FATAL: $run_id session.json identity/gain check failed" >&2; exit 1; }

  csvf="$rd/samples.csv"
  if [ -f "$csvf" ] && [ "$(stat -c %s "$csvf")" = "$csv_bytes" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if ! python3 -I -B "$PY" check-file --path "$csvf" --size "$csv_bytes" --kind "$csv_kind" --hash "$csv_hash"; then
      echo "cached $csvf fails hash; refetching"; rm -f "$csvf"
    fi
  else
    rm -f "$csvf"
  fi
  if [ ! -f "$csvf" ]; then
    fetch_big "$BASE/collect/$run_id/samples.csv" "$csvf" "$csv_bytes" "$csv_kind" "$csv_hash"
  fi
  python3 -I -B "$PY" check-csv --path "$csvf" \
    || { echo "FATAL: $run_id samples.csv failed the semantic check" >&2; exit 1; }
  echo "ok $run_id skin=$skin bytes=$csv_bytes"
  n=$((n + 1)); total=$((total + csv_bytes))
done < "$RUNS_TSV"

[ "$n" = 49 ] || { echo "FATAL: expected 49 included runs, got $n" >&2; exit 1; }
echo "runs=$n samples_csv_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DL" | cut -f1)"
