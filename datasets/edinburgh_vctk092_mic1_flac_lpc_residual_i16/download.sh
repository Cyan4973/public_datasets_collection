#!/usr/bin/env bash
# Fetch only the 660 pinned mic1 FLAC members (6 per speaker x 110 speakers,
# wav48_silence_trimmed) from the 11,747,302,977-byte VCTK-Corpus-0.92.zip on
# Edinburgh DataShare, by exact byte ranges. The archive is never fetched
# whole and no mic2 bytes are requested.
#
# 1. Licence and identity: the DSpace item must still carry dc.rights
#    "Creative Commons Attribution 4.0 International Public License"; the
#    bundle listing must still report the pinned sizes/MD5s of the zip,
#    README.txt and license_text.txt. README.txt (its COPYING section names
#    CC BY 4.0) and license_text.txt are kept as licence evidence.
# 2. Tail range (12,911,844 bytes from the central-directory offset to EOF),
#    HTTP 206 with the exact Content-Range and pinned ETag: ZIP64 records and
#    the 133,135-entry central directory. The per-speaker selection is
#    re-derived from it and must equal sources.tsv.
# 3. One exact range per member (local header + DEFLATE data), curl -r with
#    --retry and stall-based abort into a .part file, HTTP 206 + exact
#    Content-Range + pinned ETag required. Validation: local header name,
#    method 8 and data offset vs pin, DEFLATE ending exactly at range end,
#    CRC32 + size of the inflated FLAC, STREAMINFO 48 kHz / mono / 16 bit /
#    blocksize 4096 with pinned total_samples and MD5, vendor 'reference
#    libFLAC 1.3.1 20141125'. Only then is the inflated FLAC written and the
#    range file discarded. Invalid ranges are refetched (6 attempts).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="edinburgh_vctk092_mic1_flac_lpc_residual_i16"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PINNED="$RECIPE_DIR/sources.tsv"
HELPER="$RECIPE_DIR/scripts/vctk_zip.py"
JOBS="${DOWNLOAD_JOBS:-4}"

ITEM_URL="https://datashare.ed.ac.uk/server/api/core/items/30e7453c-9ea8-48b4-8e18-f96d0dc62928"
BUNDLE_URL="https://datashare.ed.ac.uk/server/api/core/bundles/029841b8-c821-4731-af32-ff6e83b4fb2a/bitstreams"
ARCHIVE_URL="https://datashare.ed.ac.uk/server/api/core/bitstreams/535f4286-e54c-4038-838c-a02285e32cb2/content"
README_URL="https://datashare.ed.ac.uk/server/api/core/bitstreams/bb7edd96-5d96-4c0e-8989-1e45597e7b72/content"
LICENSE_URL="https://datashare.ed.ac.uk/server/api/core/bitstreams/956a1688-0b59-428c-8a2f-10837433dde3/content"
ARCHIVE_BYTES=11747302977
ARCHIVE_MD5="8a6ba2946b36fcbef0212cad601f4bfa"
ARCHIVE_ETAG="\"$ARCHIVE_MD5\""
README_BYTES=5236
README_MD5="31b61beec43565e27237dbb738566a7a"
LICENSE_BYTES=17416
LICENSE_MD5="2946b37a07baeba80cea628909e28cae"
CD_OFFSET=11734391133
PER_SPEAKER=6
EXPECTED_MEMBERS=660
EXPECTED_RANGE_BYTES=87880532
UA="openzl-public-datasets-vctk-residual/1.0"

mkdir -p "$DL_DIR/flac" "$DL_DIR/ranges" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID jobs=$JOBS"
[ -s "$PINNED" ] || { echo "FATAL: missing $PINNED" >&2; exit 1; }

small_get() {  # small_get URL OUTPUT MAXBYTES
  rm -f "$2.part"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 60 --max-time 300 \
    --max-filesize "$3" --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# check_range_headers HEADERFILE START END: last response must be 206 with the
# exact Content-Range and the pinned ETag.
check_range_headers() {
  python3 -I - "$1" "$2" "$3" "$ARCHIVE_BYTES" "$ARCHIVE_ETAG" <<'PY'
import sys
path, start, end, total, etag = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), sys.argv[5]
blocks = [b for b in open(path, encoding="latin-1").read().replace("\r", "").split("\n\n") if b.strip()]
last = blocks[-1].split("\n")
status = last[0].split()
headers = {}
for line in last[1:]:
    k, _, v = line.partition(":")
    headers[k.strip().lower()] = v.strip()
if len(status) < 2 or status[1] != "206":
    raise SystemExit(f"FATAL: expected HTTP 206, got {last[0]!r}")
want = f"bytes {start}-{end}/{total}"
if headers.get("content-range") != want:
    raise SystemExit(f"FATAL: Content-Range {headers.get('content-range')!r} != {want!r}")
if headers.get("etag") != etag:
    raise SystemExit(f"FATAL: ETag {headers.get('etag')!r} != pinned {etag!r}")
PY
}

# 1. Licence statement and bitstream identity.
small_get "$ITEM_URL" "$DL_DIR/item.json" 2000000
small_get "$BUNDLE_URL" "$DL_DIR/bundle_bitstreams.json" 2000000
small_get "$README_URL" "$DL_DIR/README.txt" 100000
small_get "$LICENSE_URL" "$DL_DIR/license_text.txt" 100000
python3 -I - "$DL_DIR" "$ARCHIVE_BYTES" "$ARCHIVE_MD5" "$README_BYTES" "$README_MD5" "$LICENSE_BYTES" "$LICENSE_MD5" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

d = Path(sys.argv[1])
zsize, zmd5, rsize, rmd5, lsize, lmd5 = int(sys.argv[2]), sys.argv[3], int(sys.argv[4]), sys.argv[5], int(sys.argv[6]), sys.argv[7]
item = json.loads((d / "item.json").read_text(encoding="utf-8"))
md = item.get("metadata", {})
rights = [v["value"] for v in md.get("dc.rights", [])]
if rights != ["Creative Commons Attribution 4.0 International Public License"]:
    raise SystemExit(f"FATAL: dc.rights changed: {rights!r}")
if item.get("handle") != "10283/3443":
    raise SystemExit(f"FATAL: unexpected item handle {item.get('handle')!r}")
title = [v["value"] for v in md.get("dc.title", [])]
if not title or "CSTR VCTK Corpus" not in title[0] or "0.92" not in title[0]:
    raise SystemExit(f"FATAL: unexpected item title {title!r}")
bs = json.loads((d / "bundle_bitstreams.json").read_text(encoding="utf-8"))["_embedded"]["bitstreams"]
listed = {b["name"]: (int(b["sizeBytes"]), b["checkSum"]["value"]) for b in bs}
want = {"VCTK-Corpus-0.92.zip": (zsize, zmd5), "README.txt": (rsize, rmd5), "license_text.txt": (lsize, lmd5)}
for name, pin in want.items():
    if listed.get(name) != pin:
        raise SystemExit(f"FATAL: bitstream {name} changed: {listed.get(name)!r} != {pin!r}")
for name, (size, md5) in (("README.txt", (rsize, rmd5)), ("license_text.txt", (lsize, lmd5))):
    data = (d / name).read_bytes()
    if len(data) != size or hashlib.md5(data).hexdigest() != md5:
        raise SystemExit(f"FATAL: {name} size/MD5 mismatch")
readme = (d / "README.txt").read_text(encoding="utf-8", errors="replace")
if "Attribution 4.0 International" not in readme or "creativecommons.org/licenses/by/4.0" not in readme:
    raise SystemExit("FATAL: README.txt COPYING section no longer names CC BY 4.0")
lic = (d / "license_text.txt").read_text(encoding="utf-8", errors="replace")
if "Attribution 4.0 International" not in lic:
    raise SystemExit("FATAL: license_text.txt is not the CC BY 4.0 legal code")
print(f"license=ok rights={rights[0]!r} handle=10283/3443")
print(f"bitstreams=ok zip={zsize} md5={zmd5}")
PY

# 2. Tail range: ZIP64 records + central directory; re-derive the selection.
rm -f "$DL_DIR/zip_tail.bin.part" "$DL_DIR/zip_tail.headers"
curl --fail --silent --show-error --location \
  --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 60 \
  --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
  --range "$CD_OFFSET-$((ARCHIVE_BYTES - 1))" \
  --dump-header "$DL_DIR/zip_tail.headers" --output "$DL_DIR/zip_tail.bin.part" "$ARCHIVE_URL"
check_range_headers "$DL_DIR/zip_tail.headers" "$CD_OFFSET" "$((ARCHIVE_BYTES - 1))"
mv "$DL_DIR/zip_tail.bin.part" "$DL_DIR/zip_tail.bin"
python3 -I "$HELPER" centraldir --tail "$DL_DIR/zip_tail.bin" --out "$DL_DIR/central_directory.tsv"
python3 -I "$HELPER" select --cd "$DL_DIR/central_directory.tsv" --per-speaker "$PER_SPEAKER" --out "$DL_DIR/selection.tsv"
python3 -I "$HELPER" check --selection "$DL_DIR/selection.tsv" --pinned "$PINNED"

member_count=$(($(wc -l < "$PINNED") - 1))
range_total="$(awk -F'\t' 'NR > 1 { s += $9 } END { printf "%d", s }' "$PINNED")"
if [ "$member_count" != "$EXPECTED_MEMBERS" ] || [ "$range_total" != "$EXPECTED_RANGE_BYTES" ]; then
  echo "FATAL: pinned table has $member_count members / $range_total bytes" >&2
  exit 1
fi

# 3. Member ranges.
fetch_member() {  # fetch_member SPEAKER MEMBER LHO RANGE_END
  local speaker="$1" member="$2" lho="$3" range_end="$4"
  local base="${member##*/}"
  local out="$DL_DIR/flac/$speaker/$base"
  local part="$DL_DIR/ranges/$base.range.part" hdr="$DL_DIR/ranges/$base.headers"
  mkdir -p "$DL_DIR/flac/$speaker"
  if python3 -I "$HELPER" cached --flac "$out" --member "$member" --pinned "$PINNED"; then
    echo "ok (cached) $member"
    return 0
  fi
  local attempt
  for attempt in 1 2 3 4 5 6; do
    rm -f "$part" "$hdr"
    if curl --fail --silent --show-error --location --connect-timeout 60 \
        --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --range "$lho-$range_end" --dump-header "$hdr" --output "$part" "$ARCHIVE_URL" \
      && check_range_headers "$hdr" "$lho" "$range_end" \
      && python3 -I "$HELPER" member --range-file "$part" --member "$member" --pinned "$PINNED" --out-flac "$out"; then
      rm -f "$part" "$hdr"
      return 0
    fi
    echo "retry $member attempt $attempt" >&2
    rm -f "$out"
    sleep $((attempt * 10))
  done
  rm -f "$part" "$hdr"
  echo "FATAL: could not fetch a valid range for $member" >&2
  return 1
}
export -f fetch_member check_range_headers
export DL_DIR PINNED HELPER ARCHIVE_URL ARCHIVE_BYTES ARCHIVE_ETAG UA

python3 -I -c 'import csv, sys
for r in csv.DictReader(open(sys.argv[1], encoding="utf-8", newline=""), delimiter="\t"):
    sys.stdout.write("\0".join((r["speaker"], r["member"], r["lho"], r["range_end"])) + "\0")' "$PINNED" \
  | xargs -0 -n 4 -P "$JOBS" bash -c 'fetch_member "$@"' _ || {
    echo "FATAL: one or more members failed; re-run to resume" >&2
    exit 1
  }
rmdir "$DL_DIR/ranges" 2>/dev/null || true

python3 -I - "$DL_DIR/flac" "$PINNED" <<'PY'
import csv
import sys
from pathlib import Path

root, pinned = Path(sys.argv[1]), Path(sys.argv[2])
rows = list(csv.DictReader(pinned.open(encoding="utf-8", newline=""), delimiter="\t"))
expected = {f"{r['speaker']}/{r['member'].split('/')[-1]}": int(r["usize"]) for r in rows}
present = {str(p.relative_to(root)): p.stat().st_size for p in root.glob("*/*.flac")}
if present != expected:
    raise SystemExit(f"FATAL: FLAC set mismatch missing={sorted(set(expected) - set(present))[:5]} "
                     f"extra={sorted(set(present) - set(expected))[:5]} size_diff="
                     f"{[k for k in expected if k in present and present[k] != expected[k]][:5]}")
print(f"members=ok count={len(present)} flac_bytes={sum(present.values())}")
PY
echo "[$(date -Is)] download done dataset=$DATASET_ID"
