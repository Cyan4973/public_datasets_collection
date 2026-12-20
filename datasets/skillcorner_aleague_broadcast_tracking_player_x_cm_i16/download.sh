#!/usr/bin/env bash
# Download the 20 SkillCorner Open Data A-League broadcast-tracking JSONL files
# (git-LFS objects) plus the small lineup/metadata files, all pinned to one
# repository commit and validated by size and sha256 (sources.tsv).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="skillcorner_aleague_broadcast_tracking_player_x_cm_i16"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
COMMIT="4340d274572876239c154c90bc507a9b3250a656"
RAW_BASE="https://raw.githubusercontent.com/SkillCorner/opendata/$COMMIT"
LFS_BASE="https://media.githubusercontent.com/media/SkillCorner/opendata/$COMMIT"
LICENSE_SHA256="3384cc66ffd008209759af5e6328677eabded72756fb1f56f4f82e68e9b3c6eb"
MATCHES_SHA256="4dd7a62f966046a8fde2563e69fd044997d471b213118aed436cb23ab1fdfad0"

mkdir -p "$DOWNLOAD_DIR/matches" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

sha_of() { sha256sum "$1" | awk '{print $1}'; }

# Small pinned file: fetch whole, check sha256 (and optional size).
fetch_small() {
  local url="$1" target="$2" sha="$3" size="${4:-}"
  if [[ -f "$target" ]] && [[ "$(sha_of "$target")" == "$sha" ]]; then
    echo "verified cached $(basename "$target")"
    return 0
  fi
  rm -f "$target.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 300 \
    --output "$target.part" "$url"
  if [[ -n "$size" ]] && [[ "$(stat -c %s "$target.part")" != "$size" ]]; then
    echo "size mismatch for $url: $(stat -c %s "$target.part") != $size" >&2
    exit 1
  fi
  local got
  got="$(sha_of "$target.part")"
  if [[ "$got" != "$sha" ]]; then
    echo "sha256 mismatch for $url: $got != $sha" >&2
    exit 1
  fi
  mv "$target.part" "$target"
  echo "fetched $(basename "$target")"
}

fetch_small "$RAW_BASE/LICENSE" "$DOWNLOAD_DIR/LICENSE" "$LICENSE_SHA256"
grep -q "The MIT License" "$DOWNLOAD_DIR/LICENSE" || { echo "LICENSE is not MIT" >&2; exit 1; }
grep -q "Copyright (c) 2020 SkillCorner" "$DOWNLOAD_DIR/LICENSE" || { echo "LICENSE holder changed" >&2; exit 1; }
fetch_small "$RAW_BASE/data/matches.json" "$DOWNLOAD_DIR/matches.json" "$MATCHES_SHA256"

# matches.json must list exactly the pinned match ids.
python3 -I - "$DOWNLOAD_DIR/matches.json" "$SOURCES" <<'PY'
import csv, json, sys
listed = sorted(int(m["id"]) for m in json.load(open(sys.argv[1])))
pinned = sorted(int(r["match_id"]) for r in csv.DictReader(open(sys.argv[2]), delimiter="\t"))
if listed != pinned:
    raise SystemExit(f"matches.json ids {listed} != pinned {pinned}")
print(f"matches.json lists the {len(pinned)} pinned matches")
PY

# Validate a tracking JSONL payload: not an LFS pointer / HTML, starts with a
# SkillCorner frame object, exact size and sha256.
check_tracking() {
  local file="$1" size="$2" sha="$3"
  [[ "$(stat -c %s "$file")" == "$size" ]] || return 1
  local head
  head="$(head -c 64 "$file")"
  if [[ "$head" == version\ https://git-lfs* ]] || [[ "$head" == "<"* ]]; then
    echo "payload $file is an LFS pointer or HTML, not tracking data" >&2
    return 1
  fi
  python3 -I - "$file" <<'PY' || return 1
import json, sys
with open(sys.argv[1], "rb") as fh:
    first = json.loads(fh.readline())
need = {"frame", "timestamp", "period", "ball_data", "player_data"}
if not need.issubset(first):
    raise SystemExit(f"first line lacks SkillCorner frame keys: {sorted(first)}")
PY
  [[ "$(sha_of "$file")" == "$sha" ]] || { echo "sha256 mismatch for $file" >&2; return 1; }
  return 0
}

tail -n +2 "$SOURCES" | while IFS=$'\t' read -r MATCH TSIZE TSHA MSIZE MSHA; do
  MDIR="$DOWNLOAD_DIR/matches/$MATCH"
  mkdir -p "$MDIR"
  fetch_small "$RAW_BASE/data/matches/$MATCH/${MATCH}_match.json" "$MDIR/${MATCH}_match.json" "$MSHA" "$MSIZE"

  NAME="${MATCH}_tracking_extrapolated.jsonl"
  TARGET="$MDIR/$NAME"
  if [[ -f "$TARGET" ]] && check_tracking "$TARGET" "$TSIZE" "$TSHA"; then
    echo "verified cached $NAME"
    continue
  fi
  rm -f "$TARGET"
  URL="$LFS_BASE/data/matches/$MATCH/$NAME"
  for attempt in 1 2 3 4 5; do
    if [[ -f "$TARGET.part" ]]; then
      have="$(stat -c %s "$TARGET.part")"
      if (( have > TSIZE )); then rm -f "$TARGET.part"; fi
    fi
    if [[ -f "$TARGET.part" ]] && [[ "$(stat -c %s "$TARGET.part")" == "$TSIZE" ]]; then
      break
    fi
    echo "[$(date -Is)] fetching $NAME (attempt $attempt)"
    if curl --fail --location --silent --show-error -C - --retry 10 --retry-delay 5 \
         --speed-limit 1024 --speed-time 120 --output "$TARGET.part" "$URL"; then
      break
    fi
    sleep 10
  done
  if ! check_tracking "$TARGET.part" "$TSIZE" "$TSHA"; then
    echo "invalid tracking payload for $MATCH; removing partial file" >&2
    rm -f "$TARGET.part"
    exit 1
  fi
  mv "$TARGET.part" "$TARGET"
  echo "[$(date -Is)] fetched $NAME ($TSIZE bytes)"
done

echo "[$(date -Is)] download done dataset=$DATASET_ID"
