#!/usr/bin/env bash
# One-off resolver that produced sources.tsv (NOT part of download/build).
#
#  1. /metadata/MusopenKickstarterRecordings: check licenseurl (CC0 1.0) and the
#     size of the single 'Musopen DVD.zip' (2,414,587,817 bytes).
#  2. Range-GET the last 64 KiB of the ZIP (the item file honours Range) and
#     parse the central directory: member names, CRC-32, sizes, local header
#     offsets. All 145 MP3 members are deflated (method 8).
#  3. For every MP3 member outside 'Goldberg Variations' (32 tracks, excluded
#     to avoid overlap with the accepted Open Goldberg material), range-GET the
#     start of its deflated data, inflate the prefix
#     and read the ID3v2 TSSE tag, the LAME Info tag and the first audio frame
#     headers (16 KiB first, then just past the ID3v2 tag, which carries cover
#     art of ~200 KiB).
#  4. Keep members whose profile is exactly MPEG-1 Layer III, 320 kbit/s CBR,
#     48 kHz, joint stereo, no CRC, LAME3.99r 'Info' tag (CBR) and TSSE
#     'LAME ... 3.99.5'. Result on 2026-12-21: 87 members are 48 kHz (all
#     orchestral works and string quartets), 26 are 44.1 kHz (all Schubert piano
#     sonatas, dropped as a different MDCT line spacing / sfb partition).
#     '(take 1)' of Brahms 2/III is dropped (take 2 kept).
#  5. Select every remaining member of at most MAX_BYTES (15,000,000) bytes:
#     the shortest movements, 29 tracks from 17 works.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_WORK:-/tmp/autocollect/ia_musopen_kickstarter_mp3_quantized_spectral_lines_i16/discover}"
MAX_BYTES="${MAX_BYTES:-15000000}"
JOBS="${JOBS:-6}"
UA="openzl-public-datasets-musopen-mp3-spectrum/1.0"
ZIP_URL="https://archive.org/download/MusopenKickstarterRecordings/Musopen%20DVD.zip"
ZIP_SIZE=2414587817
mkdir -p "$WORK/heads"
export WORK UA RECIPE_DIR ZIP_URL

curl -fsS --max-time 120 --retry 5 -A "$UA" -o "$WORK/metadata.json" "https://archive.org/metadata/MusopenKickstarterRecordings"
python3 -I - "$WORK/metadata.json" "$ZIP_SIZE" <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))
assert m["metadata"]["licenseurl"] == "http://creativecommons.org/publicdomain/zero/1.0/", m["metadata"]["licenseurl"]
z = [f for f in m["files"] if f["name"] == "Musopen DVD.zip"][0]
assert int(z["size"]) == int(sys.argv[2]), z
print("license and zip size ok", z["md5"])
PY

if [ ! -s "$WORK/zip_tail.bin" ]; then
  curl -fsSL --max-time 120 --retry 5 --retry-all-errors -A "$UA" -r "$((ZIP_SIZE - 65536))-$((ZIP_SIZE - 1))" \
    -o "$WORK/zip_tail.bin" "$ZIP_URL"
fi
python3 -I "$RECIPE_DIR/scripts/discover_probe.py" centraldir "$WORK/zip_tail.bin" "$ZIP_SIZE" > "$WORK/members.json"

python3 -I - "$WORK/members.json" > "$WORK/probe_list.tsv" <<'PY'
import json, sys
for m in json.load(open(sys.argv[1])):
    if m["name"].lower().endswith(".mp3") and "/Goldberg Variations/" not in m["name"]:
        print(m["index"], m["local_header_offset"], sep="\t")
PY

probe_one() {
  local idx="$1" lho="$2" out="$WORK/heads/$1.json" bin="$WORK/heads/$1.bin"
  [ -s "$out" ] && return 0
  curl -fsSL --max-time 120 --retry 5 --retry-all-errors -A "$UA" -r "$lho-$((lho + 16383))" -o "$bin" "$ZIP_URL"
  local res need
  res="$(python3 -I "$RECIPE_DIR/scripts/discover_probe.py" head "$bin")"
  need="$(python3 -I -c 'import json,sys; print(json.loads(sys.argv[1]).get("need",""))' "$res")"
  if [ -n "$need" ]; then
    curl -fsSL --max-time 300 --retry 5 --retry-all-errors -A "$UA" -r "$lho-$((lho + need * 103 / 100 + 40000))" -o "$bin" "$ZIP_URL"
    res="$(python3 -I "$RECIPE_DIR/scripts/discover_probe.py" head "$bin")"
  fi
  printf '%s\n' "$res" > "$out"
  rm -f "$bin"
}
export -f probe_one
xargs -P "$JOBS" -L 1 bash -c 'probe_one "$@"' _ < "$WORK/probe_list.tsv"

python3 -I "$RECIPE_DIR/scripts/discover_probe.py" select "$WORK/members.json" "$WORK/heads" "$RECIPE_DIR/sources.tsv" "$MAX_BYTES"
