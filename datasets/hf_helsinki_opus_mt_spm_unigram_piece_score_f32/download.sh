#!/usr/bin/env bash
# Fetch source.spm + README.md (model card) for each of the 442 pinned OPUS-MT
# repos listed in pinned_repos.tsv, at the pinned commit revision.
# Validates: exact byte size, git blob SHA-1 (HF tree oid), SentencePiece UNIGRAM
# model with >= 1000 pieces and finite non-positive NORMAL scores, and model-card
# YAML front matter `license:` equal to the pinned license (apache-2.0/cc-by-4.0).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_helsinki_opus_mt_spm_unigram_piece_score_f32"
PINNED="$RECIPE_DIR/pinned_repos.tsv"
PINNED_SHA256="6c2bbf3037cb43424ad361b287479e68e77796934bff4a81e21a97a2bcdcfb51"
EXPECTED_REPOS=442
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/opus_spm.py"
UA="openzl-public-datasets-opus-mt-spm/1.0"
HF="https://huggingface.co"

mkdir -p "$DL_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

printf '%s  %s\n' "$PINNED_SHA256" "$PINNED" | sha256sum --check --status || {
  echo "FATAL: pinned_repos.tsv checksum mismatch" >&2; exit 1; }
python3 -I "$PY" selftest

fetch() {  # url out
  local url="$1" out="$2"
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --max-filesize 5000000 --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

n=0
fetched=0
while IFS=$'\t' read -r repo_id revision license size blob; do
  [ "$repo_id" = "repo_id" ] && continue
  n=$((n + 1))
  name="${repo_id#Helsinki-NLP/}"
  case "$name" in opus-mt-*) ;; *) echo "FATAL: bad repo id $repo_id" >&2; exit 1 ;; esac
  d="$DL_DIR/$name"
  mkdir -p "$d"
  spm="$d/source.spm"
  card="$d/README.md"
  if [ -s "$spm" ] && python3 -I "$PY" check-file "$spm" --size "$size" --blob-sha1 "$blob" >/dev/null 2>&1; then
    :
  else
    fetch "$HF/$repo_id/resolve/$revision/source.spm" "$spm"
    fetched=$((fetched + 1))
    if ! python3 -I "$PY" check-file "$spm" --size "$size" --blob-sha1 "$blob"; then
      echo "FATAL: invalid source.spm for $repo_id@$revision" >&2
      rm -f "$spm"
      exit 1
    fi
  fi
  if [ ! -s "$card" ]; then
    fetch "$HF/$repo_id/resolve/$revision/README.md" "$card"
  fi
  if ! python3 -I "$PY" check-readme "$card" "$license" >/dev/null; then
    echo "FATAL: model card for $repo_id@$revision does not declare license: $license" >&2
    rm -f "$card"
    exit 1
  fi
  if [ $((n % 25)) -eq 0 ]; then echo "progress $n/$EXPECTED_REPOS fetched_spm=$fetched"; fi
done < "$PINNED"

if [ "$n" -ne "$EXPECTED_REPOS" ]; then
  echo "FATAL: processed $n repos, expected $EXPECTED_REPOS" >&2; exit 1
fi
total=$(du -sb "$DL_DIR" | cut -f1)
echo "download_validation=ok repos=$n fetched_spm_this_run=$fetched bytes_on_disk=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
