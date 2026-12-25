#!/usr/bin/env bash
# Fetch, with HTTP range requests only, the parquet footer and the leading-row-group
# connectors.list.element.at column chunks of 64 pinned Overture Maps release 2026-12-16.0
# transportation/type=segment partition files (every 2nd part), instead of the 35.9 GB files.
# See README.md.
#
# Validation:
#  * the Overture attribution page still states the transportation theme license
#    (ODbL, (c) OpenStreetMap contributors, Data from TomTom)
#  * one anonymous S3 ListObjectsV2 call over the release prefix: every pinned key in
#    files.tsv must be listed with the pinned size and multipart ETag. If the release has
#    been retired (Overture keeps roughly two monthly releases on S3), the script stops
#    with an explicit message naming the recovery paths (Azure mirror / re-pin).
#  * per file: the last 8 bytes must end in PAR1 and give the footer length; the footer
#    range is fetched (HTTP 206, exact length) and parsed: Overture transportation schema
#    metadata, connectors.list.element.at as DOUBLE with max def 4 / max rep 1, >= 12 row
#    groups, ZSTD codec, chunk ranges inside the data area
#  * per column chunk (offsets taken from the parsed footer, not hard-coded): HTTP 206,
#    exact length, pages tile the chunk exactly, page value counts equal the footer's,
#    a full decode yields the footer's row count and only finite values in [0, 1]
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="overture_transportation_segment_connector_lr_at_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RELEASE="2026-12-16.0"
BUCKET_URL="https://overturemaps-us-west-2.s3.us-west-2.amazonaws.com"
PREFIX="release/$RELEASE/theme=transportation/type=segment/"
AZURE_URL="https://overturemapswestus2.blob.core.windows.net"
ATTRIBUTION_URL="https://docs.overturemaps.org/attribution/"
UA="openzl-public-datasets-overture/1.0"
PY="$RECIPE_DIR/scripts/overture_at.py"
# Optional recovery override: OVERTURE_BASE_URL="$AZURE_URL" bash download.sh fetches the
# same pinned keys from the Azure mirror (sizes are still checked; S3 ETags are not).
BASE_URL="${OVERTURE_BASE_URL:-$BUCKET_URL}"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID release=$RELEASE base=$BASE_URL"

retired() {
  cat >&2 <<EOF
ERROR: Overture release $RELEASE is no longer served as pinned ($1).
Overture keeps only about two monthly releases on S3. Recovery paths:
  1. the Azure mirror, if it still holds the release:
       OVERTURE_BASE_URL=$AZURE_URL bash $RECIPE_DIR/download.sh
     (same keys under the 'release' container; sizes are checked, S3 ETags are skipped)
  2. re-pin files.tsv to a current release (list $BUCKET_URL/?list-type=2&prefix=release/),
     then re-run build/verify and update the manifest totals.
EOF
  exit 1
}

# --------------------------------------------------------------- license ----
attr="$DOWNLOAD_DIR/attribution.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 \
  --max-filesize 5000000 --user-agent "$UA" --output "$attr.part" "$ATTRIBUTION_URL"
mv "$attr.part" "$attr"
python3 -I - "$attr" <<'PY'
import html, re, sys
t = open(sys.argv[1], encoding="utf-8", errors="replace").read()
t = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t)))
m = re.search(r"Transportation\W*License for theme: ODbL © OpenStreetMap contributors\. "
              r"Available under the Open Database License\s*\. Data from TomTom", t)
if not m:
    raise SystemExit("attribution page no longer states the transportation ODbL / OSM / TomTom license")
print("license_validation=ok:", m.group(0))
PY

# --------------------------------------------------------------- listing ----
if [ "$BASE_URL" = "$BUCKET_URL" ]; then
  listing="$DOWNLOAD_DIR/s3_listing.xml"
  curl --fail --silent --show-error --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 \
    --max-filesize 5000000 --user-agent "$UA" --output "$listing.part" \
    "$BUCKET_URL/?list-type=2&prefix=$PREFIX" || retired "S3 listing request failed"
  mv "$listing.part" "$listing"
  python3 -I - "$listing" "$RECIPE_DIR/files.tsv" <<'PY' || retired "pinned keys missing or changed in the S3 listing"
import sys, xml.etree.ElementTree as ET
ns = {"s": "http://s3.amazonaws.com/doc/2006-03-01/"}
root = ET.parse(sys.argv[1]).getroot()
if root.find("s:IsTruncated", ns).text != "false":
    raise SystemExit("listing unexpectedly truncated")
listed = {c.find("s:Key", ns).text: (int(c.find("s:Size", ns).text), c.find("s:ETag", ns).text.strip('"'))
          for c in root.findall("s:Contents", ns)}
bad = 0
pinned = 0
for line in open(sys.argv[2], encoding="utf-8"):
    if not line.strip() or line.startswith("#"):
        continue
    part, key, size, etag = line.rstrip("\n").split("\t")
    pinned += 1
    if listed.get(key) != (int(size), etag):
        print(f"pinned {key} size={size} etag={etag}; listed {listed.get(key)}", file=sys.stderr)
        bad += 1
if bad:
    raise SystemExit(f"{bad} pinned files missing or changed")
print(f"listing_validation=ok listed={len(listed)} pinned={pinned}")
PY
fi

# --------------------------------------------------------------- helpers ----
fetch_range() {  # url first last dest : one HTTP 206 range, exact length, retried
  local url="$1" first="$2" last="$3" dest="$4"
  local want=$((last - first + 1)) attempt code got
  for attempt in 1 2 3 4 5 6; do
    rm -f "$dest.part"
    code="$(curl --fail --location --silent --show-error \
      --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 120 \
      --max-filesize $((want + 65536)) --range "$first-$last" --user-agent "$UA" \
      --write-out '%{http_code}' --output "$dest.part" "$url" || true)"
    got=0
    [ -f "$dest.part" ] && got="$(wc -c < "$dest.part")"
    if [ "$code" = "206" ] && [ "$got" -eq "$want" ]; then
      mv "$dest.part" "$dest"
      return 0
    fi
    if [ "$code" = "404" ] || [ "$code" = "403" ]; then
      rm -f "$dest.part"
      retired "HTTP $code for $url"
    fi
    echo "range $first-$last attempt $attempt: http=$code bytes=$got want=$want; retrying" >&2
    sleep $((attempt * 5))
  done
  rm -f "$dest.part"
  echo "ERROR: range $first-$last of $url failed" >&2
  return 1
}

# ----------------------------------------------------------------- files ----
total=0
nfiles=0
while IFS=$'\t' read -r part key size etag; do
  case "$part" in ''|'#'*) continue ;; esac
  url="$BASE_URL/$key"
  fdir="$DOWNLOAD_DIR/$(printf 'part-%05d' "$part")"
  mkdir -p "$fdir"
  footer="$fdir/footer.bin"

  if [ "$BASE_URL" != "$BUCKET_URL" ]; then  # mirror path: size check via HEAD
    hsize="$(curl --silent --show-error --head --max-time 60 --retry 5 --retry-delay 3 --retry-all-errors \
      --user-agent "$UA" "$url" | tr -d '\r' | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
    [ "$hsize" = "$size" ] || retired "mirror size $hsize != pinned $size for $key"
  fi

  if ! { [ -f "$footer" ] && python3 -I -B "$PY" footer --tail "$footer" --size "$size" > /dev/null 2>&1; }; then
    fetch_range "$url" $((size - 8)) $((size - 1)) "$fdir/tail8.bin"
    flen="$(python3 -I - "$fdir/tail8.bin" <<'PY'
import struct, sys
b = open(sys.argv[1], "rb").read()
if len(b) != 8 or b[4:] != b"PAR1":
    raise SystemExit("file does not end in PAR1")
n = struct.unpack("<I", b[:4])[0]
if not 1000 < n < 64 * 1024 * 1024:
    raise SystemExit(f"implausible footer length {n}")
print(n)
PY
)"
    fetch_range "$url" $((size - 8 - flen)) $((size - 1)) "$footer"
    rm -f "$fdir/tail8.bin"
  fi
  ranges="$(python3 -I -B "$PY" footer --tail "$footer" --size "$size")"
  fbytes="$(wc -c < "$footer")"
  total=$((total + fbytes))
  echo "[$(date -Is)] part $part footer_validation=ok footer_bytes=$fbytes"

  while IFS=$'\t' read -r rg start length nvals; do
    dest="$fdir/$(printf 'rg%03d' "$rg").chunk"
    total=$((total + length))
    if [ -f "$dest" ] && [ "$(wc -c < "$dest")" -eq "$length" ] && \
       python3 -I -B "$PY" check-chunk --tail "$footer" --size "$size" --rg "$rg" --chunk "$dest" > /dev/null 2>&1; then
      continue
    fi
    rm -f "$dest"
    fetch_range "$url" "$start" $((start + length - 1)) "$dest"
    if ! out="$(python3 -I -B "$PY" check-chunk --tail "$footer" --size "$size" --rg "$rg" --chunk "$dest")"; then
      rm -f "$dest"
      echo "ERROR: part $part rg $rg failed validation; removed" >&2
      exit 1
    fi
    echo "part $part $out bytes=$length"
  done <<<"$ranges"
  nfiles=$((nfiles + 1))
done < "$RECIPE_DIR/files.tsv"

[ "$nfiles" -eq 64 ] || { echo "ERROR: expected 64 files, processed $nfiles" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$nfiles range_bytes=$total"
