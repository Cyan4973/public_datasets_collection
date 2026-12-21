#!/usr/bin/env bash
# One-off resolver that produced sources.tsv (NOT part of download/build).
# Documents how the pinned file list was chosen; re-running it later may give a
# slightly different list because the Commons category keeps growing.
#
#  1. Commons API: every file in Category:Spoken English Wikipedia
#     (generator=categorymembers, prop=imageinfo with url|size|mime|sha1|
#     timestamp|metadata|extmetadata[LicenseShortName|LicenseUrl|Artist]).
#  2. Pre-filter on API facts: mime application/ogg; LicenseShortName in
#     {CC BY-SA 2.5, CC BY-SA 3.0, CC BY-SA 4.0, CC BY 3.0, CC BY 4.0, CC0,
#     Public domain}; MediaWiki Ogg metadata shows exactly one stream, of type
#     Vorbis, vorbis_version 0, 1 channel, 44100 Hz, vendor starting
#     'Xiph.Org libVorbis I '.
#  3. Range-GET the first 16 KiB (64 KiB/512 KiB if the headers do not fit)
#     of each survivor and parse the three Vorbis headers with
#     scripts/vorbis_floor1.py: same ident facts again, comment vendor
#     'Xiph.Org libVorbis I *', and every mode's channel-0 floor is floor1 with
#     multiplier 2 (all floors in the setup are type 1).
#  4. Sort survivors by title and keep every STRIDE-th (offset 0) so the pinned
#     download is about TARGET_BYTES.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$REPO_ROOT/staging/wikimedia_commons_spoken_enwiki_vorbis_floor1_y0_u8"
WORK="${DISCOVER_WORK:-/tmp/autocollect/wikimedia_commons_spoken_enwiki_vorbis_floor1_y0_u8/discover}"
TARGET_BYTES="${TARGET_BYTES:-1600000000}"
JOBS="${JOBS:-2}"
UA="openzl-public-datasets-collection/1.0 (dataset recipe wikimedia_commons_spoken_enwiki_vorbis_floor1_y0_u8; https://github.com/facebook/openzl) curl"
mkdir -p "$WORK/listing" "$WORK/head" "$WORK/probe"
export WORK UA RECIPE_DIR

# Wikimedia answers 429 when the shared egress is busy: back off and retry.
polite_get() {
  local out="$1"; shift
  local n
  for n in 1 2 3 4 5 6 7 8 9 10; do
    if curl -fsS --max-time 180 -A "$UA" -o "$out" "$@"; then return 0; fi
    sleep $((30 * n))
  done
  return 1
}
export -f polite_get

API='https://commons.wikimedia.org/w/api.php'
Q='action=query&format=json&formatversion=2&generator=categorymembers&gcmtitle=Category:Spoken_English_Wikipedia&gcmtype=file&gcmlimit=100&gcmsort=sortkey&prop=imageinfo&iiprop=url|size|mime|sha1|timestamp|metadata|extmetadata&iiextmetadatafilter=LicenseShortName|LicenseUrl|Artist&maxlag=5'
if [ ! -e "$WORK/listing/done" ]; then
  rm -f "$WORK"/listing/p*.json
  cont=""
  i=0
  while :; do
    out="$WORK/listing/p$(printf %03d $i).json"
    polite_get "$out" "$API?$Q$cont"
    cont="$(python3 -I -B -c 'import json,sys,urllib.parse; d=json.load(open(sys.argv[1])); assert "query" in d, d.get("error"); c=d.get("continue"); print("&"+urllib.parse.urlencode(c) if c else "")' "$out")"
    i=$((i + 1))
    [ -z "$cont" ] && break
    sleep 4
  done
  touch "$WORK/listing/done"
fi

python3 -I -B - "$WORK" > "$WORK/candidates.tsv" <<'PY'
import collections, glob, html, json, re, sys
work = sys.argv[1]
ALLOWED = {"CC BY-SA 2.5", "CC BY-SA 3.0", "CC BY-SA 4.0", "CC BY 3.0", "CC BY 4.0", "CC0", "Public domain"}

def kv(lst):
    return {e["name"]: e["value"] for e in lst} if isinstance(lst, list) else {}

def text(s):
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    return re.sub(r"\s+", " ", s).strip()

pages = {}
for f in sorted(glob.glob(f"{work}/listing/p*.json")):
    for p in json.load(open(f))["query"]["pages"]:
        if "imageinfo" in p:
            pages[p["title"]] = p
why = collections.Counter()
seen = set()
for title in sorted(pages):
    p = pages[title]
    ii = p["imageinfo"][0]
    em = ii.get("extmetadata", {})
    lic = em.get("LicenseShortName", {}).get("value", "")
    if ii["mime"] != "application/ogg":
        why["mime " + ii["mime"]] += 1; continue
    if lic not in ALLOWED:
        why["license " + lic] += 1; continue
    md = kv(ii.get("metadata"))
    streams = list(kv(md.get("streams")).values())
    if len(streams) != 1:
        why[f"streams={len(streams)}"] += 1; continue
    s = kv(streams[0])
    hdr = kv(s.get("header"))
    if s.get("type") != "Vorbis":
        why["type " + str(s.get("type"))] += 1; continue
    if hdr.get("audio_sample_rate") != 44100:
        why[f"rate {hdr.get('audio_sample_rate')}"] += 1; continue
    if hdr.get("audio_channels") != 1:
        why[f"channels {hdr.get('audio_channels')}"] += 1; continue
    if not str(s.get("vendor", "")).startswith("Xiph.Org libVorbis I "):
        why["vendor " + str(s.get("vendor"))[:30]] += 1; continue
    if ii["sha1"] in seen:
        why["duplicate sha1"] += 1; continue
    seen.add(ii["sha1"])
    url = ii["url"].split("?")[0]
    print("\t".join([str(p["pageid"]), title, url, str(ii["size"]), ii["sha1"], ii["timestamp"],
                     f"{ii.get('duration', 0):.3f}", lic, em.get("LicenseUrl", {}).get("value", ""),
                     text(em.get("Artist", {}).get("value", ""))[:300].replace("\t", " ")]))
print(f"listing={len(pages)} candidates={len(seen)}", file=sys.stderr)
for k, n in why.most_common():
    print(f"  prefilter dropped {n}: {k}", file=sys.stderr)
PY
echo "candidates=$(wc -l < "$WORK/candidates.tsv")"

probe_one() {
  local sha="$1" url="$2"
  local out="$WORK/probe/$sha.json"
  [ -s "$out" ] && return 0
  local head="$WORK/head/$sha.bin" res=""
  for end in 16383 65535 524287; do
    polite_get "$head" -L -r "0-$end" "$url" || { echo "FATAL: range fetch failed $url (re-run to resume)" >&2; return 1; }
    res="$(python3 -I -B "$RECIPE_DIR/scripts/vorbis_floor1.py" probe "$head")"
    case "$res" in *"stream ends before the three Vorbis headers"*) continue ;; esac
    break
  done
  printf '%s\n' "$res" > "$out"
  rm -f "$head"
  sleep 0.5
}
export -f probe_one
cut -f3,5 "$WORK/candidates.tsv" | awk -F'\t' '{print $2"\t"$1}' | xargs -P "$JOBS" -L 1 bash -c 'probe_one "$1" "$2"' _

python3 -I -B - "$WORK" "$RECIPE_DIR/sources.tsv" "$TARGET_BYTES" <<'PY'
import collections, json, math, sys
from pathlib import Path
work, out, target = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
rows = [l.split("\t") for l in (work / "candidates.tsv").read_text().splitlines()]
ok, why = [], collections.Counter()
for r in rows:
    pr = json.loads((work / "probe" / f"{r[4]}.json").read_text())
    if "error" in pr:
        why["probe error: " + pr["error"][:60]] += 1; continue
    if pr["channels"] != 1 or pr["rate"] != 44100:
        why["ident"] += 1; continue
    if not pr["vendor"].startswith("Xiph.Org libVorbis I "):
        why["vendor " + pr["vendor"][:40]] += 1; continue
    if pr["floor_types"] != [[1, 2]]:
        why[f"floors {pr['floor_types']}"] += 1; continue
    if any(p[1:] != [1, 2] for p in pr["plan"]):
        why["ch0 floor plan"] += 1; continue
    ok.append(r + [pr["vendor"], str(pr["bitrate_nominal"]), str(pr["blocksize_0"]), str(pr["blocksize_1"])])
ok.sort(key=lambda r: r[1])
total = sum(int(r[3]) for r in ok)
stride = max(1, math.ceil(total / target))
sel = ok[::stride]
# Upstream originals whose own bytes are corrupt (SHA-1 equals the Commons API value,
# yet Ogg page CRCs fail; ffmpeg agrees). Found at build time 2026-12-20; dropped
# from the stride subset rather than relaxing the fail-hard reader.
UPSTREAM_CORRUPT = {"7df9bb4c569a6651ee32175b97f9be6305b3cc95"}  # File:Hugo "Hurley" Reyes.ogg, CRC mismatch page 547
sel = [r for r in sel if r[4] not in UPSTREAM_CORRUPT]
hdr = ["pageid", "title", "url", "size_bytes", "sha1", "upload_timestamp", "duration_s", "license_short_name",
       "license_url", "artist", "vendor", "bitrate_nominal", "blocksize_0", "blocksize_1"]
out.write_text("\t".join(hdr) + "\n" + "".join("\t".join(r) + "\n" for r in sel))
print(f"probed={len(rows)} eligible={len(ok)} eligible_bytes={total} stride={stride} kept={len(sel)} kept_bytes={sum(int(r[3]) for r in sel)}")
for k, n in why.most_common():
    print(f"  probe dropped {n}: {k}")
print("vendors", collections.Counter(r[10] for r in sel).most_common())
print("licenses", collections.Counter(r[7] for r in sel).most_common())
print("bitrates", collections.Counter(r[11] for r in sel).most_common(12))
PY
