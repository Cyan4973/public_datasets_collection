#!/usr/bin/env bash
# Download the 29 pinned Musopen Kickstarter MP3 tracks (members of the CC0
# Internet Archive item's 'Musopen DVD.zip', fetched one by one through the
# archive.org zip-member URL) plus the item metadata (license evidence).
#
# The zip-member endpoint extracts on the fly and ignores HTTP Range (it
# answers 200 with the whole member), so a broken transfer cannot be resumed:
# each member (3.9-14.9 MB) is re-fetched whole, up to 8 attempts, with
# stall-based abort (--speed-limit/--speed-time, no hard --max-time).
# Every file must match the pinned size and the CRC-32 from the ZIP central
# directory, and must carry the expected encoder profile (TSSE LAME 3.99.5,
# LAME3.99r CBR Info tag, MPEG-1 Layer III 320 kbit/s 48 kHz joint stereo, and
# the pinned Info frame count).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ia_musopen_kickstarter_mp3_quantized_spectral_lines_i16"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
JOBS="${DOWNLOAD_JOBS:-3}"
UA="openzl-public-datasets-musopen-mp3-spectrum/1.0"
ITEM="MusopenKickstarterRecordings"
ZIP_URL="https://archive.org/download/$ITEM/Musopen%20DVD.zip"
mkdir -p "$DL_DIR/files" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID jobs=$JOBS"

SOURCES="$RECIPE_DIR/sources.tsv"
[ -s "$SOURCES" ] || { echo "FATAL: missing $SOURCES" >&2; exit 1; }

# Item metadata: license evidence and the ZIP identity (small JSON).
meta="$DL_DIR/item_metadata.json"
curl -fsS --retry 8 --retry-delay 5 --retry-all-errors --max-time 120 -A "$UA" \
  -o "$meta.part" "https://archive.org/metadata/$ITEM"
mv "$meta.part" "$meta"
python3 -I - "$meta" <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))
md = m.get("metadata", {})
if md.get("licenseurl") != "http://creativecommons.org/publicdomain/zero/1.0/":
    sys.exit(f"FATAL: item licenseurl is {md.get('licenseurl')!r}, expected CC0 1.0")
if md.get("uploader") != "aaron@musopen.org":
    sys.exit(f"FATAL: unexpected uploader {md.get('uploader')!r}")
z = [f for f in m.get("files", []) if f.get("name") == "Musopen DVD.zip"]
if not z or int(z[0]["size"]) != 2414587817 or z[0]["md5"] != "cf506391f2f3c430102327ea3e6516c1":
    sys.exit(f"FATAL: 'Musopen DVD.zip' changed upstream: {z}")
print("item metadata ok: CC0 1.0, uploader aaron@musopen.org, zip size/md5 unchanged")
PY

export DL_DIR UA ZIP_URL

fetch_one() {
  local idx="$1" member="$2" size="$3" crc="$4"
  local dest="$DL_DIR/files/$(printf '%03d' "$idx").mp3"
  local check='import sys, zlib
p, size, crc = sys.argv[1], int(sys.argv[2]), int(sys.argv[3], 16)
d = open(p, "rb").read()
sys.exit(0 if len(d) == size and zlib.crc32(d) == crc else 1)'
  if [ -s "$dest" ] && python3 -I -c "$check" "$dest" "$size" "$crc"; then
    echo "ok (cached) $idx $member"
    return 0
  fi
  local enc url attempt
  enc="$(python3 -I -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$member")"
  url="$ZIP_URL/$enc"
  for attempt in 1 2 3 4 5 6 7 8; do
    rm -f "$dest.part"
    if curl -fL --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 \
         -sS -A "$UA" -o "$dest.part" "$url" \
       && python3 -I -c "$check" "$dest.part" "$size" "$crc"; then
      mv "$dest.part" "$dest"
      echo "ok $idx $member ($size bytes, crc32 $crc, attempt $attempt)"
      return 0
    fi
    echo "retry $idx attempt $attempt: transfer, size or CRC-32 check failed (got $(stat -c %s "$dest.part" 2>/dev/null || echo 0) bytes)" >&2
    sleep $((attempt * 10))
  done
  rm -f "$dest.part"
  echo "FATAL: $idx $member failed after 8 attempts" >&2
  return 1
}
export -f fetch_one

python3 -I -c 'import sys
for line in open(sys.argv[1]).read().splitlines()[1:]:
    sys.stdout.write("\0".join(line.split("\t")[:4]) + "\0")' "$SOURCES" \
  | xargs -0 -n 4 -P "$JOBS" bash -c 'fetch_one "$@"' _ || {
    echo "FATAL: one or more members failed; re-run to retry" >&2
    exit 1
  }

# Semantic check of every file's encoder profile (whole-stream decoding happens in build.sh).
python3 -I - "$SOURCES" "$DL_DIR/files" "$RECIPE_DIR/scripts" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[3])
import mp3l3

rows = [l.split("\t") for l in Path(sys.argv[1]).read_text().splitlines()[1:]]
bad, total = [], 0
for r in rows:
    idx, member, size, info_frames, audio_start = r[0], r[1], int(r[2]), int(r[6]), int(r[7])
    p = Path(sys.argv[2]) / f"{int(idx):03d}.mp3"
    data = p.read_bytes()
    total += len(data)
    try:
        start, texts = mp3l3.parse_id3v2(data)
        if "LAME" not in texts.get("TSSE", "") or "3.99.5" not in texts.get("TSSE", ""):
            raise mp3l3.Mp3FormatError(f"TSSE {texts.get('TSSE')!r}")
        if start != audio_start:
            raise mp3l3.Mp3FormatError(f"audio start {start} != pinned {audio_start}")
        hdr = mp3l3.decode_header(int.from_bytes(data[start:start + 4], "big"))
        lame = mp3l3.parse_lame_info(data[start:start + hdr["frame_length"]], hdr["crc"])
        if not lame or lame["encoder"] != "LAME3.99r" or lame["tag"] != "Info" or lame["vbr_method"] != 1:
            raise mp3l3.Mp3FormatError(f"LAME tag {lame}")
        if lame.get("xing_frames") != info_frames:
            raise mp3l3.Mp3FormatError(f"Info frames {lame.get('xing_frames')} != pinned {info_frames}")
        mp3l3.decode_header(int.from_bytes(data[start + hdr["frame_length"]:start + hdr["frame_length"] + 4], "big"))
    except (mp3l3.Mp3FormatError, ValueError, IndexError) as exc:
        bad.append(f"{idx} {member}: {exc}")
if bad:
    print("FATAL: semantically invalid payloads:\n  " + "\n  ".join(bad), file=sys.stderr)
    sys.exit(1)
print(f"semantic_check=ok files={len(rows)} bytes={total}")
PY
echo "[$(date -Is)] download done dataset=$DATASET_ID"
