#!/usr/bin/env bash
# One-off resolver that produced sources.tsv (NOT part of download/build).
# Documents how the pinned file list was chosen; re-running it today may give
# a slightly different list because the archive.org collection keeps growing.
#
#  1. advancedsearch listing of collection:librivoxaudio AND mediatype:audio
#     (identifier, licenseurl, addeddate, language), sorted by identifier.
#  2. keep public-domain licenseurl (PD Mark 1.0, CC0 1.0, CC publicdomain),
#     identifiers matching _librivox[0-9]*$, addeddate in [2012-07-01, 2021-08-01)
#     (the era whose IA 64 kbps derivatives were made by LAME 3.99r), excluding
#     the Geoffrey Edwards items used by internetarchive_librivox_hires_speech_f32.
#  3. take every STRIDE-th identifier (offset 0) of that sorted list.
#  4. per identifier: /metadata/<id>; re-check item licenseurl; choose the
#     lexicographically first file named *_64kb.mp3 with source=derivative and
#     format='64Kbps MP3'; range-GET its head and require an MPEG-2 L3
#     64k/22.05k mono first frame carrying the LAME Info tag with the exact
#     encoder profile (LAME3.99r, CBR, lowpass 11 kHz, ATH/flags 20, 64 kbps,
#     misc 66, preset 64). Items failing any test are dropped, not replaced.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$REPO_ROOT/staging/internetarchive_librivox_mp3_granule_global_gain_u8"
WORK="${DISCOVER_WORK:-/tmp/autocollect/internetarchive_librivox_mp3_granule_global_gain_u8/discover}"
STRIDE="${STRIDE:-20}"
JOBS="${JOBS:-6}"
UA="openzl-public-datasets-librivox-mp3-side-info/1.0"
mkdir -p "$WORK/meta" "$WORK/head" "$WORK/probe"
export WORK UA RECIPE_DIR

LISTING_URL='https://archive.org/advancedsearch.php?q=collection%3Alibrivoxaudio+AND+mediatype%3Aaudio&fl%5B%5D=identifier&fl%5B%5D=licenseurl&fl%5B%5D=addeddate&fl%5B%5D=language&sort%5B%5D=identifier+asc&rows=30000&output=json'
if [ ! -s "$WORK/listing.json" ]; then
  curl -fsS --max-time 600 --retry 5 -A "$UA" -o "$WORK/listing.json.part" "$LISTING_URL"
  mv "$WORK/listing.json.part" "$WORK/listing.json"
fi

python3 -I - "$WORK/listing.json" "$STRIDE" > "$WORK/probe_ids.tsv" <<'PY'
import json, re, sys
docs = json.load(open(sys.argv[1]))["response"]["docs"]
stride = int(sys.argv[2])
ok = ("creativecommons.org/publicdomain/mark/1.0/", "creativecommons.org/publicdomain/zero/1.0/",
      "creativecommons.org/licenses/publicdomain/")
exclude = {"divinenames_2608_librivox", "buddhistpsalms_2603_librivox", "pseudodionysius", "buddhistpsalms"}
sel = [d for d in docs
       if any((d.get("licenseurl") or "").endswith(o) for o in ok)
       and re.search(r"_librivox\d*$", d["identifier"])
       and "2012-07-01" <= d.get("addeddate", "") < "2021-08-01"
       and d["identifier"] not in exclude]
sel.sort(key=lambda d: d["identifier"])
print(f"eligible={len(sel)} stride={stride}", file=sys.stderr)
for d in sel[::stride]:
    lang = d.get("language")
    if isinstance(lang, list):
        lang = "+".join(lang)
    print("\t".join([d["identifier"], d.get("addeddate", ""), str(lang or ""), d.get("licenseurl", "")]))
PY
echo "probe_ids=$(wc -l < "$WORK/probe_ids.tsv")"

probe_one() {
  local id="$1"
  local out="$WORK/probe/$id.json"
  [ -s "$out" ] && return 0
  local meta="$WORK/meta/$id.json"
  [ -s "$meta" ] || curl -fsS --max-time 120 --retry 3 -A "$UA" -o "$meta" "https://archive.org/metadata/$id" || { echo '{"error":"metadata fetch"}' > "$out"; return 0; }
  local choice
  choice="$(python3 -I - "$meta" <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))
lic = m.get("metadata", {}).get("licenseurl", "") or ""
ok = ("creativecommons.org/publicdomain/mark/1.0/", "creativecommons.org/publicdomain/zero/1.0/",
      "creativecommons.org/licenses/publicdomain/")
if not any(lic.endswith(o) for o in ok):
    print("ERR\tlicense " + lic); sys.exit()
fs = sorted((f for f in m.get("files", []) if f["name"].endswith("_64kb.mp3")
             and f.get("source") == "derivative" and f.get("format") == "64Kbps MP3"), key=lambda f: f["name"])
if not fs:
    print("ERR\tno 64Kbps MP3 derivative"); sys.exit()
f = fs[0]
print("\t".join(["OK", f["name"], f["size"], f["md5"], str(f.get("length", "")), f.get("original", ""), lic]))
PY
)"
  if [ "${choice%%$'\t'*}" != "OK" ]; then
    python3 -I -c 'import json,sys; print(json.dumps({"error": sys.argv[1]}))' "${choice#*$'\t'}" > "$out"; return 0
  fi
  IFS=$'\t' read -r _ fn size md5 length original lic <<< "$choice"
  local head="$WORK/head/$id.bin"
  curl -fsS -L --max-time 120 --retry 3 -A "$UA" -r 0-65535 -o "$head" "https://archive.org/download/$id/$fn" || { echo '{"error":"head fetch"}' > "$out"; return 0; }
  local res
  res="$(python3 -I "$RECIPE_DIR/scripts/mp3_side_info.py" head "$head" || true)"
  local need
  need="$(python3 -I -c 'import json,sys; print(json.loads(sys.argv[1]).get("need_offset",""))' "$res" 2>/dev/null || true)"
  if [ -n "$need" ]; then
    curl -fsS -L --max-time 120 --retry 3 -A "$UA" -r "$need-$((need + 2047))" -o "$head.2" "https://archive.org/download/$id/$fn" || { echo '{"error":"head2 fetch"}' > "$out"; return 0; }
    res="$(python3 -I "$RECIPE_DIR/scripts/mp3_side_info.py" head "$head.2" "$need" || true)"
  fi
  python3 -I - "$res" "$id" "$fn" "$size" "$md5" "$length" "$original" "$lic" > "$out" <<'PY'
import json, sys
res = json.loads(sys.argv[1] or '{"error":"empty probe"}')
res.update(dict(zip(["identifier", "file", "size", "md5", "length", "original", "licenseurl"], sys.argv[2:])))
print(json.dumps(res))
PY
}
export -f probe_one
cut -f1 "$WORK/probe_ids.tsv" | xargs -P "$JOBS" -I{} bash -c 'probe_one "$@"' _ {}

python3 -I - "$WORK" "$RECIPE_DIR/sources.tsv" <<'PY'
import collections, json, sys
from pathlib import Path
work, out = Path(sys.argv[1]), Path(sys.argv[2])
expected = ["Info", "LAME3.99r", 0, 1, 11000, 20, 64, 66, 64]
ids = [line.split("\t") for line in (work / "probe_ids.tsv").read_text().splitlines()]
rows, reasons = [], collections.Counter()
for ident, added, lang, _lic in ids:
    r = json.loads((work / "probe" / f"{ident}.json").read_text())
    if "error" in r:
        reasons["error: " + r["error"][:60]] += 1
        continue
    if r.get("profile") != expected:
        reasons["profile " + " ".join(map(str, r.get("profile", [])))] += 1
        continue
    if r.get("protection_bit") != 1:
        reasons["crc"] += 1
    rows.append([ident, r["file"], r["size"], r["md5"], added[:10], lang, r["licenseurl"],
                 str(r["lame"]["xing_frames"]), str(r["lame"]["xing_bytes"]), str(r["audio_start"])])
hdr = ["identifier", "file", "size_bytes", "md5", "addeddate", "language", "licenseurl",
       "xing_frames", "xing_audio_bytes", "audio_start"]
out.write_text("\t".join(hdr) + "\n" + "".join("\t".join(r) + "\n" for r in rows))
print(f"probed={len(ids)} kept={len(rows)} total_bytes={sum(int(r[2]) for r in rows)}")
for k, n in reasons.most_common():
    print(f"  dropped {n}: {k}")
PY
