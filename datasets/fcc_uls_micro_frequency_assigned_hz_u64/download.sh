#!/usr/bin/env bash
# Fetch only the FR.dat and HD.dat members (plus the tiny 'counts' member) of
# the FCC ULS weekly complete microwave file l_micro.zip (Part 101 fixed
# microwave plus Part 74/78 auxiliary services), by HTTP byte ranges. EN.dat
# (licensee names/addresses) and every other member are never fetched.
#
# The weekly file is replaced every Sunday, so no checksum can be pinned.
# Instead: the ETag/Last-Modified/size of the snapshot are recorded, every
# range request carries If-Range with that ETag (a changed file answers 200
# with the whole body, which --max-filesize refuses and the 206 check
# rejects), the central directory is re-read on every run (no hardcoded
# offsets), and each member is validated by local header, CRC32, inflated
# size, the archive's own line counts and the per-line field count.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fcc_uls_micro_frequency_assigned_hz_u64"
URL="https://data.fcc.gov/download/pub/uls/complete/l_micro.zip"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-fcc-uls/1.0"
TAIL_BYTES=262144
ZIPTOOL="$RECIPE_DIR/scripts/ulszip.py"

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID url=$URL"

# 1. Snapshot identity (one-byte range GET, follows redirects).
HDRS="$DL/snapshot_headers.txt"
curl -fsSL --retry 10 --retry-delay 5 --retry-all-errors --max-time 120 --user-agent "$UA" \
  -r 0-0 -D "$HDRS.tmp" -o /dev/null "$URL"
mv "$HDRS.tmp" "$HDRS"
hdr() { grep -i "^$1:" "$HDRS" | tail -n 1 | cut -d' ' -f2- | tr -d '\r'; }
ETAG="$(hdr etag)"
LAST_MODIFIED="$(hdr last-modified)"
TOTAL="$(hdr content-range | sed -n 's#^bytes 0-0/\([0-9][0-9]*\)$#\1#p')"
[ -n "$ETAG" ] || { echo "FATAL: no ETag in the response" >&2; exit 1; }
[ -n "$TOTAL" ] || { echo "FATAL: no Content-Range total in the response (server ignored Range?)" >&2; exit 1; }
[ "$TOTAL" -gt 100000000 ] || { echo "FATAL: archive only $TOTAL bytes" >&2; exit 1; }
echo "snapshot etag=$ETAG last_modified=\"$LAST_MODIFIED\" size=$TOTAL"

# A previous partial run against another weekly snapshot is discarded.
STATE="$DL/snapshot.etag"
if [ -f "$STATE" ] && [ "$(cat "$STATE")" != "$ETAG" ]; then
  echo "snapshot changed since the last run ($(cat "$STATE") -> $ETAG); discarding old spans"
  rm -f "$DL"/*.span "$DL"/*.span.part "$DL"/zip_tail.bin "$DL"/zip_plan.json "$DL"/download_meta.json
fi
printf '%s' "$ETAG" > "$STATE"

# range_fetch START END OUT: resumable byte-range fetch of [START, END] into OUT.
range_fetch() {
  local start="$1" end="$2" out="$3" want have code attempt
  want=$((end - start + 1))
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$want" ]; then
    echo "cache_hit $out ($want bytes)"; return 0
  fi
  rm -f "$out"
  touch "$out.part"
  for attempt in $(seq 1 30); do
    have="$(stat -c %s "$out.part")"
    if [ "$have" -gt "$want" ]; then echo "FATAL: $out.part larger than the span" >&2; exit 1; fi
    [ "$have" = "$want" ] && break
    code=000
    code="$(curl -sS --location --retry 5 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      -H "If-Range: $ETAG" --max-filesize "$((want - have))" \
      -r "$((start + have))-$end" -w '%{http_code}' -o "$out.chunk" "$URL")" || true
    if [ "$code" = "206" ] && [ -s "$out.chunk" ]; then
      cat "$out.chunk" >> "$out.part"
    else
      echo "warn: http=$code attempt=$attempt range=$((start + have))-$end"
      if [ "$code" = "200" ]; then
        echo "FATAL: server answered 200 to If-Range: the weekly file changed during the download; re-run" >&2
        rm -f "$out.chunk" "$STATE"; exit 1
      fi
      sleep 10
    fi
    rm -f "$out.chunk"
  done
  [ "$(stat -c %s "$out.part")" = "$want" ] || { echo "FATAL: could not complete $out" >&2; exit 1; }
  mv "$out.part" "$out"
  echo "fetched $out ($want bytes)"
}

# 2. Zip tail -> central directory -> member plan.
TAIL_START=$((TOTAL - TAIL_BYTES))
range_fetch "$TAIL_START" "$((TOTAL - 1))" "$DL/zip_tail.bin"
python3 -I "$ZIPTOOL" plan "$DL/zip_tail.bin" "$TOTAL" "$DL/zip_plan.json"

span_of() {
  python3 -I -c 'import json,sys; m=json.load(open(sys.argv[1]))["members"][sys.argv[2]]; print(m["span_start"], m["span_end_exclusive"]-1)' \
    "$DL/zip_plan.json" "$1"
}

# 3. Members: counts (archive line counts), HD.dat (license headers), FR.dat (frequencies).
for member in counts HD.dat FR.dat; do
  read -r s e < <(span_of "$member")
  echo "member=$member range=$s-$e bytes=$((e - s + 1))"
  range_fetch "$s" "$e" "$DL/$member.span"
done

# 4. Semantic validation (local header, CRC32, size, line count, field count).
python3 -I "$ZIPTOOL" validate "$DL/zip_plan.json" "$DL/counts.span" counts
python3 -I "$ZIPTOOL" validate "$DL/zip_plan.json" "$DL/HD.dat.span" HD.dat 59 "$DL/counts.span"
python3 -I "$ZIPTOOL" validate "$DL/zip_plan.json" "$DL/FR.dat.span" FR.dat 30 "$DL/counts.span"

# 5. The snapshot must not have changed while we were fetching.
END_ETAG="$(curl -fsSL --max-time 120 --user-agent "$UA" -r 0-0 -D - -o /dev/null "$URL" | grep -i '^etag:' | tail -n 1 | cut -d' ' -f2- | tr -d '\r')"
if [ "$END_ETAG" != "$ETAG" ]; then
  echo "FATAL: ETag changed during the download ($ETAG -> $END_ETAG); re-run" >&2
  rm -f "$STATE"; exit 1
fi

python3 -I - "$DL" "$URL" "$ETAG" "$LAST_MODIFIED" "$TOTAL" <<'EOF'
import json, sys, datetime
dl, url, etag, lm, total = sys.argv[1:]
import struct, zlib
plan = json.load(open(f"{dl}/zip_plan.json"))
# The archive's own 'counts' member starts with 'File Creation Date: ...'; record it
# as a second snapshot anchor next to the ETag/Last-Modified.
raw = open(f"{dl}/counts.span", "rb").read()
n, e = struct.unpack("<HH", raw[26:30])
cm = plan["members"]["counts"]
body = raw[30 + n + e:30 + n + e + cm["compressed_size"]]
txt = (zlib.decompress(body, -15) if cm["method"] == 8 else body).decode("ascii")
created = next((l.split(":", 1)[1].strip() for l in txt.splitlines() if l.startswith("File Creation Date")), "")
meta = {"url": url, "etag": etag, "last_modified": lm, "archive_size": int(total),
        "counts_file_creation_date": created,
        "fetched_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "members": {k: plan["members"][k] for k in ("counts", "HD.dat", "FR.dat")}}
open(f"{dl}/download_meta.json", "w").write(json.dumps(meta, indent=1, sort_keys=True) + "\n")
print("download_meta written:", f"{dl}/download_meta.json")
EOF
echo "[$(date -Is)] download done dataset=$DATASET_ID"
