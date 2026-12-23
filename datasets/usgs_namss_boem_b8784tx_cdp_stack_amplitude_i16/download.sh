#!/usr/bin/env bash
# Fetch only the 74 conforming CDP-stack SEG-Y members of the NAMSS
# B-87-84-TX survey zip by HTTP range requests:
#   1. HEAD + one-byte range GET: the zip must still be 836,136,062 bytes.
#   2. NAMSS About page: the public-domain statement must still be present.
#   3. Central directory + EOCD tail (7,047 bytes at offset 836,129,015),
#      sha256-pinned; lists the 96 Data/SEGY/*.segy members.
#   4. A 16 KiB head (local header + deflate prefix) of every SEG-Y member;
#      the SEG-Y binary header decides conformance (format 1, ns 1725,
#      4000 us, sorting 4, fold 120). The conforming set must equal the
#      pinned members.tsv (names, offsets, sizes, CRC32, trace counts).
#   5. Each conforming member's raw deflate stream, resumably (206 range
#      chunks appended to a .part file, stall-based abort, no --max-time),
#      then inflated, CRC32-checked and walked trace by trace.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_namss_boem_b8784tx_cdp_stack_amplitude_i16"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/namss_segy.py"
MEMBERS="$RECIPE_DIR/members.tsv"

ZIP_URL="https://walrus.wr.usgs.gov/namss/data/1984/namss.B-87-84-TX.mcs.airgun.zip"
ABOUT_URL="https://walrus.wr.usgs.gov/namss/about/"
ZIP_SIZE=836136062
CD_OFFSET=836129015
TAIL_LEN=7047            # 7,025-byte central directory + 22-byte EOCD
TAIL_SHA256="115114d989f5af1c6cc33a5bd8529ab6005bf06045f9aaa4ea9e3e7e06f1cb48"
HEAD_LEN=16384
LICENSE_PHRASE="Data downloaded from NAMSS are in the public domain and have no restrictions on usage or publication"
UA="openzl-public-datasets-usgs-namss/1.0"
MAX_ATTEMPTS="${MAX_ATTEMPTS:-20}"

mkdir -p "$DL/heads" "$DL/members" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$HELPER" selftest

# fetch_range URL START LENGTH OUT: resumable byte-range fetch into OUT.
fetch_range() {
  local url="$1" start="$2" length="$3" out="$4"
  local part="$out.part" chunk="$out.chunk" hdr="$out.hdr"
  local attempt have code rc first
  [ -s "$out" ] && [ "$(stat -c %s "$out")" -eq "$length" ] && return 0
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" -gt "$length" ]; then
      echo "discarding oversized partial $part ($have > $length)"
      rm -f "$part"; have=0
    fi
    if [ "$have" -eq "$length" ]; then
      mv "$part" "$out"
      return 0
    fi
    first=$((start + have))
    rc=0
    code="$(curl --silent --show-error --location --connect-timeout 30 \
      --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      --range "$first-$((start + length - 1))" --dump-header "$hdr" \
      --output "$chunk" --write-out '%{http_code}' "$url")" || rc=$?
    if [ "$code" = "206" ] && grep -qi "^content-range: bytes $first-$((start + length - 1))/$ZIP_SIZE" "$hdr"; then
      [ -f "$chunk" ] && cat "$chunk" >> "$part"
    else
      echo "attempt $attempt $(basename "$out"): unexpected response code=$code rc=$rc; discarding chunk"
      grep -i '^content-range:' "$hdr" 2>/dev/null || true
    fi
    rm -f "$chunk" "$hdr"
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" -eq "$length" ]; then
      mv "$part" "$out"
      return 0
    fi
    echo "attempt $attempt $(basename "$out"): rc=$rc have=$have/$length; retrying"
    sleep $((attempt < 6 ? attempt * 5 : 30))
  done
  echo "FATAL: could not fetch $(basename "$out") after $MAX_ATTEMPTS attempts" >&2
  return 1
}

# 1. Source identity: HEAD size and a one-byte range GET.
curl --silent --show-error --location --head --connect-timeout 30 --max-time 120 \
  --retry 5 --retry-delay 5 --retry-all-errors --user-agent "$UA" \
  --dump-header "$DL/zip.head.txt" --output /dev/null "$ZIP_URL"
len="$(grep -i '^content-length:' "$DL/zip.head.txt" | tail -n 1 | tr -dc '0-9')"
if [ "$len" != "$ZIP_SIZE" ]; then
  echo "FATAL: zip content-length '$len' != pinned $ZIP_SIZE (source changed)" >&2
  exit 1
fi
echo "zip HEAD ok size=$len $(grep -i '^last-modified:' "$DL/zip.head.txt" | tail -n 1 | tr -d '\r')"
rm -f "$DL/probe.bin"
fetch_range "$ZIP_URL" 0 1 "$DL/probe.bin"
[ "$(od -An -tx1 "$DL/probe.bin" | tr -d ' \n')" = "50" ] || { echo "FATAL: zip does not start with 'P'" >&2; exit 1; }
rm -f "$DL/probe.bin"

# 2. Rights evidence.
curl --silent --show-error --location --fail --connect-timeout 30 --max-time 120 \
  --retry 5 --retry-delay 5 --retry-all-errors --user-agent "$UA" \
  --output "$DL/namss_about.html" "$ABOUT_URL"
if ! python3 -I -c 'import sys,re,html; t=open(sys.argv[1],encoding="utf-8",errors="replace").read(); t=html.unescape(re.sub(r"\s+"," ",re.sub(r"<[^>]+>"," ",t))); sys.exit(0 if sys.argv[2] in t else 1)' "$DL/namss_about.html" "$LICENSE_PHRASE"; then
  echo "FATAL: NAMSS About page no longer carries the public-domain statement" >&2
  exit 1
fi
echo "license statement present: \"$LICENSE_PHRASE\""

# 3. Central directory (pinned sha256).
fetch_range "$ZIP_URL" "$CD_OFFSET" "$TAIL_LEN" "$DL/zip_tail.bin"
if ! python3 -I "$HELPER" check-cd "$DL/zip_tail.bin" "$TAIL_SHA256" "$ZIP_SIZE" > "$DL/cd_segy_entries.tsv"; then
  echo "FATAL: central directory failed validation" >&2
  rm -f "$DL/zip_tail.bin"
  exit 1
fi
echo "central directory ok sha256=$TAIL_SHA256 segy_members=$(wc -l < "$DL/cd_segy_entries.tsv")"

# 4. Member heads and header-based selection.
: > "$DL/selection.tsv.part"
: > "$DL/excluded.tsv.part"
while IFS=$'\t' read -r -u 3 name lho cs us crc; do
  line="$(basename "$name" .segy)"
  fetch_range "$ZIP_URL" "$lho" "$HEAD_LEN" "$DL/heads/$line.head"
  res="$(python3 -I "$HELPER" check-head "$DL/heads/$line.head" "$name" "$lho" "$cs" "$us" "$crc")"
  case "$res" in
    conforming*)
      set -- $res
      printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$line" "$lho" "$2" "$cs" "$us" "$crc" "$3" >> "$DL/selection.tsv.part" ;;
    excluded*)
      printf '%s\t%s\n' "$line" "$res" >> "$DL/excluded.tsv.part"
      echo "excluded $line: ${res#excluded }" ;;
    *) echo "FATAL: unexpected head result for $line: $res" >&2; exit 1 ;;
  esac
done 3< "$DL/cd_segy_entries.tsv"
sort -t $'\t' -k2,2n "$DL/selection.tsv.part" > "$DL/selection.tsv"
mv "$DL/excluded.tsv.part" "$DL/excluded.tsv"
rm -f "$DL/selection.tsv.part"
if ! diff <(tail -n +2 "$MEMBERS") "$DL/selection.tsv"; then
  echo "FATAL: header-selected conforming members differ from pinned members.tsv" >&2
  exit 1
fi
echo "selection ok: $(wc -l < "$DL/selection.tsv") conforming members, $(wc -l < "$DL/excluded.tsv") excluded by header"

# 5. Member deflate streams.
i=0
total=0
while IFS=$'\t' read -r -u 3 line lho off cs us crc traces; do
  [ "$line" = "line" ] && continue
  i=$((i + 1))
  out="$DL/members/$line.deflate"
  if [ -s "$out" ] && python3 -I "$HELPER" check-member "$out" "$cs" "$us" "$crc" "$traces" > /dev/null 2>&1; then
    echo "[$i] cached $line ok"
  else
    rm -f "$out"
    [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out.part"
    echo "[$(date -Is)] [$i] fetching $line bytes=$cs offset=$off"
    fetch_range "$ZIP_URL" "$off" "$cs" "$out"
    if ! python3 -I "$HELPER" check-member "$out" "$cs" "$us" "$crc" "$traces"; then
      echo "FATAL: $line failed CRC/SEG-Y validation; removed so a re-run refetches" >&2
      rm -f "$out"
      exit 1
    fi
  fi
  total=$((total + cs))
done 3< "$MEMBERS"
[ "$i" -eq 74 ] || { echo "FATAL: processed $i members, expected 74" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID members=$i member_bytes=$total bytes_on_disk=$(du -sb "$DL" | cut -f1)"
