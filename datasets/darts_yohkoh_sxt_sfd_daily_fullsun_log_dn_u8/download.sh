#!/usr/bin/env bash
# Fetch the 520 Yohkoh SXT daily full-sun GIFs pinned in sources.tsv (every
# 7th listed file of sxt_daily1/, 87,466,677 bytes total) from the anonymous
# ISAS/JAXA DARTS archive. Paced: batches of 100 files, at most 4 parallel
# transfers. Resumable: accepted files are kept; .part files that fail the
# checks are discarded and re-fetched in the next round.
# Each body must be exactly the pinned size and start with a GIF87a/89a
# 512x512 header whose 256-entry global colour table has the pinned MD5
# (HTML/error bodies are rejected). Finally every file is strictly decoded
# (scripts/sxt_sfd.py validate: one 512x512 non-interlaced frame, no local
# table, LZW to exactly 262,144 indices) and SHA256SUMS is written.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="darts_yohkoh_sxt_sfd_daily_fullsun_log_dn_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://data.darts.isas.jaxa.jp/pub/yohkoh/isas-origin/sxt_daily1"
UA="openzl-public-datasets-yohkoh-sxt-download/1.0"
SOURCES="$RECIPE_DIR/sources.tsv"
EXPECTED_FILES=520
EXPECTED_BYTES=87466677
BATCH=100
MAX_ROUNDS=40

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

n="$(awk -F'\t' 'NR>1' "$SOURCES" | wc -l)"
[[ "$n" = "$EXPECTED_FILES" ]] || { echo "sources.tsv has $n files, expected $EXPECTED_FILES" >&2; exit 1; }
b="$(awk -F'\t' 'NR>1{s+=$4} END{print s}' "$SOURCES")"
[[ "$b" = "$EXPECTED_BYTES" ]] || { echo "sources.tsv sums to $b bytes, expected $EXPECTED_BYTES" >&2; exit 1; }

PY=(python3 -I -B "$RECIPE_DIR/scripts/sxt_sfd.py" --repo-root "$REPO_ROOT"
    --data-dir "$DATA_DIR" --sources "$SOURCES")

# Liveness: one-byte range GET on the first pinned file.
first="$(awk -F'\t' 'NR==2{print $2"/"$3}' "$SOURCES")"
curl -fsSL --max-time 60 --retry 3 -r 0-0 -o /dev/null "$BASE/$first"

# Leftover .part files from an interrupted run are re-checked first.
"${PY[@]}" accept

round=0
stalls=0
cfg="$DOWNLOAD_DIR/fetch.cfg"
while :; do
  "${PY[@]}" plan --limit "$BATCH" > "$cfg"
  [[ -s "$cfg" ]] || break
  round=$((round + 1))
  (( round <= MAX_ROUNDS )) || { echo "download did not converge after $MAX_ROUNDS rounds" >&2; exit 1; }
  before="$(find "$DOWNLOAD_DIR" -name 'sfd*.gif' -type f | wc -l)"
  curl --globoff --fail --silent --show-error --location \
       --retry 5 --retry-delay 3 --retry-all-errors \
       --connect-timeout 30 --speed-limit 1024 --speed-time 60 \
       --user-agent "$UA" --parallel --parallel-max 4 -K "$cfg" \
    || echo "[$(date -Is)] round $round: some transfers failed (will retry)"
  "${PY[@]}" accept
  after="$(find "$DOWNLOAD_DIR" -name 'sfd*.gif' -type f | wc -l)"
  echo "[$(date -Is)] round $round: files $before -> $after of $EXPECTED_FILES"
  if (( after == before )); then
    stalls=$((stalls + 1))
    (( stalls < 5 )) || { echo "no progress in 5 consecutive rounds" >&2; exit 1; }
    sleep 30
  else
    stalls=0
    sleep 2
  fi
done
rm -f "$cfg"

have="$(find "$DOWNLOAD_DIR" -name 'sfd*.gif' -type f | wc -l)"
[[ "$have" = "$EXPECTED_FILES" ]] || { echo "have $have files, expected $EXPECTED_FILES" >&2; exit 1; }
stray="$(find "$DOWNLOAD_DIR" -type f ! -name 'sfd*.gif' ! -name SHA256SUMS ! -name validation.tsv | head -5)"
[[ -z "$stray" ]] || { echo "stray files in $DOWNLOAD_DIR: $stray" >&2; exit 1; }

"${PY[@]}" validate

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$have bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
