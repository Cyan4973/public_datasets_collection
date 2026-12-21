#!/usr/bin/env bash
# Download the pinned Spoken English Wikipedia Ogg Vorbis recordings listed in
# sources.tsv from upload.wikimedia.org, after re-checking every file's current
# Commons license (LicenseShortName), size and SHA-1 through the Commons API.
# Each file must match the pinned size and SHA-1, and its Vorbis headers must
# show mono 44100 Hz, the pinned 'Xiph.Org libVorbis I' vendor, and floor1
# multiplier 2 for channel 0 in every mode.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="wikimedia_commons_spoken_enwiki_vorbis_floor1_y0_u8"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
JOBS="${DOWNLOAD_JOBS:-1}"
UA="openzl-public-datasets-collection/1.0 (dataset recipe $DATASET_ID; https://github.com/facebook/openzl) curl"
mkdir -p "$DL_DIR/files" "$DL_DIR/api" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID jobs=$JOBS"

SOURCES="$RECIPE_DIR/sources.tsv"
[ -s "$SOURCES" ] || { echo "FATAL: missing $SOURCES" >&2; exit 1; }

# Wikimedia answers 429 when busy: back off politely and retry (small API calls only).
polite_get() {
  local out="$1"; shift
  local n
  for n in 1 2 3 4 5 6 7 8 9 10; do
    if curl -fsS --max-time 180 -A "$UA" -o "$out.part" "$@"; then mv "$out.part" "$out"; return 0; fi
    sleep $((30 * n))
  done
  rm -f "$out.part"
  return 1
}

# 1. Current license / size / SHA-1 of every pinned file, 50 page ids per API call.
API='https://commons.wikimedia.org/w/api.php?action=query&format=json&formatversion=2&prop=imageinfo&iiprop=size|sha1|extmetadata&iiextmetadatafilter=LicenseShortName|LicenseUrl&pageids='
rm -f "$DL_DIR"/api/imageinfo_*.json
tail -n +2 "$SOURCES" | cut -f1 | split -l 50 - "$DL_DIR/api/batch_"
k=0
for b in "$DL_DIR"/api/batch_*; do
  ids="$(paste -sd'|' "$b" | sed 's/|/%7C/g')"
  polite_get "$DL_DIR/api/imageinfo_$(printf %03d $k).json" "$API$ids"
  rm -f "$b"
  k=$((k + 1))
  sleep 2
done
python3 -I -B - "$SOURCES" "$DL_DIR/api" <<'PY'
import glob, json, sys
ALLOWED = {"CC BY-SA 2.5", "CC BY-SA 3.0", "CC BY-SA 4.0", "CC BY 3.0", "CC BY 4.0", "CC0", "Public domain"}
lines = open(sys.argv[1]).read().splitlines()
hdr = lines[0].split("\t")
rows = [dict(zip(hdr, l.split("\t"))) for l in lines[1:] if l]
live = {}
for f in sorted(glob.glob(sys.argv[2] + "/imageinfo_*.json")):
    d = json.load(open(f))
    for p in d["query"]["pages"]:
        live[str(p["pageid"])] = p
bad = []
for r in rows:
    p = live.get(r["pageid"])
    if p is None or "imageinfo" not in p:
        bad.append(f"{r['title']}: page missing"); continue
    ii = p["imageinfo"][0]
    lic = ii.get("extmetadata", {}).get("LicenseShortName", {}).get("value", "")
    if lic != r["license_short_name"] or lic not in ALLOWED:
        bad.append(f"{r['title']}: license now {lic!r} (pinned {r['license_short_name']!r})")
    if ii["sha1"] != r["sha1"] or str(ii["size"]) != r["size_bytes"]:
        bad.append(f"{r['title']}: current file version differs from pinned sha1/size")
if bad:
    print("FATAL: license/version re-check failed:\n  " + "\n  ".join(bad[:20]), file=sys.stderr)
    sys.exit(1)
print(f"license_check=ok files={len(rows)}")
PY

# 2. The recordings themselves (resumable).
export DL_DIR UA
fetch_one() {
  local url="$1" size="$2" sha1="$3"
  local dest="$DL_DIR/files/$sha1.ogg"
  if [ -s "$dest" ] && [ "$(stat -c %s "$dest")" = "$size" ]; then
    :
  else
    local n ok=0
    for n in 1 2 3 4 5 6; do
      # upload.wikimedia.org throttles with HTTP 429: resume with growing back-off.
      if curl -fL -C - --retry 10 --retry-delay 30 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 -sS -A "$UA" -o "$dest.part" "$url"; then
        ok=1; break
      fi
      # A completed .part makes curl -C - fail with 416; accept it if the size matches.
      if [ -s "$dest.part" ] && [ "$(stat -c %s "$dest.part")" = "$size" ]; then ok=1; break; fi
      sleep $((60 * n))
    done
    [ "$ok" = 1 ] || { echo "FATAL: transfer failed $url" >&2; return 1; }
    local got
    got="$(stat -c %s "$dest.part")"
    if [ "$got" != "$size" ]; then
      echo "FATAL: size mismatch $url expected=$size got=$got" >&2
      rm -f "$dest.part"
      return 1
    fi
    mv "$dest.part" "$dest"
    sleep 1
  fi
  if ! printf '%s  %s\n' "$sha1" "$dest" | sha1sum --check --status; then
    echo "FATAL: sha1 mismatch $url (expected $sha1); removing" >&2
    rm -f "$dest"
    return 1
  fi
  echo "ok $sha1 $size"
}
export -f fetch_one
tail -n +2 "$SOURCES" | cut -f3-5 | xargs -P "$JOBS" -L 1 bash -c 'fetch_one "$@"' _ || {
  echo "FATAL: one or more files failed; re-run to resume" >&2
  exit 1
}

# 3. Semantic check of every file's Vorbis headers (whole-stream parsing happens in build.sh).
python3 -I -B - "$SOURCES" "$DL_DIR/files" "$RECIPE_DIR/scripts" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[3])
import vorbis_floor1 as vf
lines = Path(sys.argv[1]).read_text().splitlines()
hdr = lines[0].split("\t")
rows = [dict(zip(hdr, l.split("\t"))) for l in lines[1:] if l]
bad, total = [], 0
for r in rows:
    p = Path(sys.argv[2]) / f"{r['sha1']}.ogg"
    total += p.stat().st_size
    with open(p, "rb") as f:
        head = f.read(1 << 20)
    try:
        info, _ = vf.parse_headers(head, allow_truncated=True)
    except vf.VorbisError as exc:
        bad.append(f"{r['title']}: {exc}"); continue
    plan = vf.channel0_floor_plan(info)
    if info["channels"] != 1 or info["rate"] != 44100 or info["vendor"] != r["vendor"]:
        bad.append(f"{r['title']}: ident/vendor {info['channels']} {info['rate']} {info['vendor']!r}")
    elif set(info["floors"]) != {(1, 2)} or any(p[1:] != (1, 2) for p in plan):
        bad.append(f"{r['title']}: floor configuration {sorted(set(info['floors']))}")
if bad:
    print("FATAL: semantically invalid payloads:\n  " + "\n  ".join(bad[:20]), file=sys.stderr)
    sys.exit(1)
print(f"semantic_check=ok files={len(rows)} bytes={total}")
PY
echo "[$(date -Is)] download done dataset=$DATASET_ID"
