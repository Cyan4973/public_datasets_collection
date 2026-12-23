#!/usr/bin/env bash
# Download the pinned Prelinger Archives MPEG-2 program-stream originals listed
# in sources.tsv (Internet Archive 'prelinger' collection), plus each item's
# licenseurl. Every file is checked against the pinned size and MD5 from
# archive.org /metadata, and its first 256 KiB must decode (pure-Python
# macroblock parser) as MPEG-2 MP@ML 368x480 29.97 fps 3.5 Mbit/s 4:2:0
# interlaced frame-picture video with P f_codes (7,5) and B f_codes (7,5,7,5).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ia_prelinger_mpeg2_forward_motion_vector_horizontal_i16"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
JOBS="${DOWNLOAD_JOBS:-4}"
UA="openzl-public-datasets-prelinger-mpeg2-mv/1.0"
mkdir -p "$DL_DIR/files" "$DL_DIR/licenseurl" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID jobs=$JOBS"

SOURCES="$RECIPE_DIR/sources.tsv"
[ -s "$SOURCES" ] || { echo "FATAL: missing $SOURCES" >&2; exit 1; }
export DL_DIR UA

fetch_one() {
  local ident="$1" fn="$2" size="$3" md5="$4"
  local dir="$DL_DIR/files/$ident"
  local dest="$dir/$fn"
  mkdir -p "$dir"
  local lic="$DL_DIR/licenseurl/$ident.json"
  if [ ! -s "$lic" ]; then
    curl -fsS --max-time 120 --retry 5 --retry-delay 3 --retry-all-errors -A "$UA" \
      -o "$lic.part" "https://archive.org/metadata/$ident/metadata/licenseurl"
    mv "$lic.part" "$lic"
  fi
  grep -Eq '"result" *: *"http://creativecommons\.org/licenses/publicdomain/"' "$lic" \
    || { echo "FATAL: $ident licenseurl is not public domain: $(cat "$lic")" >&2; return 1; }
  if [ -s "$dest" ] && [ "$(stat -c %s "$dest")" = "$size" ]; then
    :
  else
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 -sS -A "$UA" \
      -o "$dest.part" "https://archive.org/download/$ident/$fn" || {
        # A completed .part makes curl -C - fail with 416; accept it if the size matches.
        [ -s "$dest.part" ] && [ "$(stat -c %s "$dest.part")" = "$size" ] || { echo "FATAL: transfer failed $ident/$fn" >&2; return 1; }
      }
    local got
    got="$(stat -c %s "$dest.part")"
    if [ "$got" != "$size" ]; then
      echo "FATAL: size mismatch $ident/$fn expected=$size got=$got" >&2
      [ "$got" -gt "$size" ] && rm -f "$dest.part"
      return 1
    fi
    mv "$dest.part" "$dest"
  fi
  if ! printf '%s  %s\n' "$md5" "$dest" | md5sum --check --status; then
    echo "FATAL: md5 mismatch $ident/$fn (expected $md5); removing" >&2
    rm -f "$dest"
    return 1
  fi
  echo "ok $ident/$fn $size"
}
export -f fetch_one

tail -n +2 "$SOURCES" | cut -f1-4 | xargs -P "$JOBS" -L 1 bash -c 'fetch_one "$@"' _ || {
  echo "FATAL: one or more files failed; re-run to resume" >&2
  exit 1
}

# Semantic check of every file head (the whole stream is decoded by build.sh).
python3 -I - "$SOURCES" "$DL_DIR/files" "$RECIPE_DIR/scripts" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[3])
import mpeg2_mv as m

rows = [l.split("\t") for l in Path(sys.argv[1]).read_text().splitlines()[1:] if l]
total = 0
bad = []
for r in rows:
    ident, fn, size = r[0], r[1], int(r[2])
    p = Path(sys.argv[2]) / ident / fn
    if p.stat().st_size != size:
        bad.append(f"{ident}: size")
        continue
    with open(p, "rb") as fh:
        head = fh.read(262144)
    try:
        _, st = m.decode_head(head)
    except (m.FormatError, m.ProfileError) as exc:
        bad.append(f"{ident}: {type(exc).__name__}: {exc}")
        continue
    probs = m.profile_problems(st)
    if probs:
        bad.append(f"{ident}: {'; '.join(probs)}")
    total += size
if bad:
    print("FATAL: semantically invalid payloads:\n  " + "\n  ".join(bad[:20]), file=sys.stderr)
    sys.exit(1)
print(f"semantic_check=ok files={len(rows)} bytes={total}")
PY
echo "[$(date -Is)] download done dataset=$DATASET_ID"
