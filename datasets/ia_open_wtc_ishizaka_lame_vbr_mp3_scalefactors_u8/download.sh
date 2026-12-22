#!/usr/bin/env bash
# Download the 48 Internet Archive 'VBR MP3' derivatives of the Open
# Well-Tempered Clavier (Kimiko Ishizaka, CC0) pinned in sources.tsv, plus the
# item metadata and the first-party public-domain statement. Every file is
# checked against its pinned size, MD5 and SHA-1 (from archive.org /metadata)
# and must carry an MPEG-1 Layer III 48 kHz stereo frame sync followed by a
# Xing frame with the LAME3.99r VBR (method 4) tag.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ia_open_wtc_ishizaka_lame_vbr_mp3_scalefactors_u8"
ITEM="bach-well-tempered-clavier-book-1"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
JOBS="${DOWNLOAD_JOBS:-4}"
UA="openzl-public-datasets-wtc-mp3-scalefactors/1.0"
mkdir -p "$DL_DIR/files" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID jobs=$JOBS"

SOURCES="$RECIPE_DIR/sources.tsv"
[ -s "$SOURCES" ] || { echo "FATAL: missing $SOURCES" >&2; exit 1; }

# 1. Item metadata: license fields, and the pinned checksums must still be the live ones.
meta="$DL_DIR/item_metadata.json"
curl -fsSL --max-time 300 --retry 5 --retry-delay 3 --retry-all-errors -A "$UA" \
  -o "$meta.part" "https://archive.org/metadata/$ITEM"
mv "$meta.part" "$meta"
python3 -I - "$meta" "$SOURCES" <<'PY'
import json, sys, urllib.parse
d = json.load(open(sys.argv[1]))
m = d.get("metadata", {})
lic, rights = m.get("licenseurl", ""), m.get("rights", "")
if lic not in ("http://creativecommons.org/publicdomain/mark/1.0/", "http://creativecommons.org/publicdomain/zero/1.0/"):
    sys.exit(f"FATAL: unexpected licenseurl {lic!r}")
if "CC0" not in rights:
    sys.exit(f"FATAL: rights field lacks the CC0 statement: {rights!r}")
if m.get("creator") != "Kimiko Ishizaka":
    sys.exit(f"FATAL: unexpected creator {m.get('creator')!r}")
live = {urllib.parse.quote(f["name"]): f for f in d["files"] if f.get("format") == "VBR MP3"}
rows = [l.split("\t") for l in open(sys.argv[2]).read().splitlines()[1:]]
bad = [r[1] for r in rows if r[1] not in live or (live[r[1]]["size"], live[r[1]]["md5"], live[r[1]]["sha1"]) != (r[2], r[3], r[4])]
if len(rows) != 48 or bad:
    sys.exit(f"FATAL: pinned sources differ from live metadata ({len(rows)} rows, {len(bad)} mismatches: {bad[:3]})")
print(f"metadata=ok licenseurl={lic} rights={rights!r} pinned_files={len(rows)}")
PY

# 2. First-party public-domain statement (license evidence; content check only).
lp="$DL_DIR/welltemperedclavier_release.html"
curl -fsSL --max-time 120 --retry 5 --retry-delay 3 -A "$UA" -o "$lp.part" \
  "https://welltemperedclavier.org/kimiko-ishizaka-releases-open-well-tempered-clavier.html"
mv "$lp.part" "$lp"
grep -q "into the public domain" "$lp" && grep -q "Creative Commons Zero" "$lp" \
  || { echo "FATAL: welltemperedclavier.org release page lacks the public-domain / CC0 statement" >&2; exit 1; }
echo "license_page=ok"

# 3. The 48 MP3 derivatives.
export DL_DIR UA ITEM
fetch_one() {
  local track="$1" path="$2" size="$3" md5="$4" sha1="$5"
  local dest="$DL_DIR/files/$track.mp3"
  if [ -s "$dest" ] && [ "$(stat -c %s "$dest")" = "$size" ]; then
    :
  else
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 -sS -A "$UA" \
      -o "$dest.part" "https://archive.org/download/$ITEM/$path" || {
        # A completed .part makes curl -C - fail with 416; accept it if the size matches.
        [ -s "$dest.part" ] && [ "$(stat -c %s "$dest.part")" = "$size" ] || { echo "FATAL: transfer failed track $track" >&2; return 1; }
      }
    local got
    got="$(stat -c %s "$dest.part")"
    if [ "$got" != "$size" ]; then
      echo "FATAL: size mismatch track $track expected=$size got=$got" >&2
      rm -f "$dest.part"
      return 1
    fi
    mv "$dest.part" "$dest"
  fi
  if ! printf '%s  %s\n' "$md5" "$dest" | md5sum --check --status \
     || ! printf '%s  %s\n' "$sha1" "$dest" | sha1sum --check --status; then
    echo "FATAL: checksum mismatch track $track; removing" >&2
    rm -f "$dest"
    return 1
  fi
  echo "ok track=$track bytes=$size"
}
export -f fetch_one
tail -n +2 "$SOURCES" | cut -f1-5 | xargs -P "$JOBS" -L 1 bash -c 'fetch_one "$@"' _ || {
  echo "FATAL: one or more files failed; re-run to resume" >&2
  exit 1
}

# 4. Semantic check: ID3v2 skipped, MPEG-1 Layer III 48 kHz stereo sync, Xing frame with LAME3.99r VBR tag.
python3 -I - "$SOURCES" "$DL_DIR/files" "$RECIPE_DIR/scripts" <<'PY'
import struct, sys
from pathlib import Path
sys.path.insert(0, sys.argv[3])
import mp3sf as m
rows = [l.split("\t") for l in Path(sys.argv[1]).read_text().splitlines()[1:]]
bad, total = [], 0
for r in rows:
    p = Path(sys.argv[2]) / f"{r[0]}.mp3"
    data = p.read_bytes()
    total += len(data)
    try:
        s = m.audio_start(data)
        hd = m.decode_header(struct.unpack(">I", data[s:s + 4])[0])
        x = m.parse_xing(data[s:s + hd["frame_length"]], hd["crc"])
        if x is None or x["tag"] != "Xing" or x["encoder"] != "LAME3.99r" or x["vbr_method"] != 4:
            raise m.Mp3FormatError(f"Xing/LAME tag {x}")
        if not x["frames"] or not x["bytes"]:
            raise m.Mp3FormatError("Xing tag lacks frame/byte counts")
    except (m.Mp3FormatError, IndexError, struct.error) as exc:
        bad.append(f"track {r[0]}: {exc}")
if bad:
    sys.exit("FATAL: semantically invalid payloads:\n  " + "\n  ".join(bad))
print(f"semantic_check=ok files={len(rows)} bytes={total}")
PY
echo "[$(date -Is)] download done dataset=$DATASET_ID"
