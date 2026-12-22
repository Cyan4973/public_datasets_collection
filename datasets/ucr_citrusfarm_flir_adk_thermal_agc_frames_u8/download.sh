#!/usr/bin/env bash
# CitrusFarm (UC Riverside ARCS Lab, AWS Open Data bucket ucr-robotics,
# CC BY-SA 4.0): fetch evenly spaced chunk byte ranges of the 8 FLIR ADK
# thermal ROS bags of the 7 sequences, selected through each bag's own index.
#
# Steps (all anonymous HTTPS against the public S3 bucket):
#   1. S3 ListObjectsV2 of citrus-farm-dataset/: every pinned bag must still
#      have its pinned Size and ETag (scripts/bags.tsv); drift is fatal.
#   2. License evidence: AWS open-data-registry YAML and the project page must
#      still state CC BY-SA 4.0.
#   3. Per bag: range-GET bytes 0..8191 (magic + 4096-byte op 0x03 bag header
#      record), read index_pos/chunk_count, range-GET index_pos..EOF (connection
#      op 0x07 + chunk-info op 0x06 records). index_pos, chunk_count, the
#      /flir/adk/image_thermal connection id and its message total must match
#      the pins.
#   4. Deterministic plan (stride 26 chunks, about one frame every 7.8 s),
#      pinned by SHA-256 of plan.tsv: 806 chunk ranges, 793,041,192 bytes.
#   5. One curl per chunk range chunk_pos..next_chunk_pos-1 (about 0.98 MB);
#      each range must be exactly one op 0x05 chunk (compression=none) plus its
#      op 0x04 index records, and hold a valid mono8 640x512 thermal image.
# Re-runs skip ranges that are already present and valid.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ucr_citrusfarm_flir_adk_thermal_agc_frames_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/adk_bag.py"
PINS="$RECIPE_DIR/scripts/bags.tsv"
BUCKET="https://ucr-robotics.s3.us-west-2.amazonaws.com"
BASE="$BUCKET/citrus-farm-dataset"
LIST_URL="$BUCKET/?list-type=2&prefix=citrus-farm-dataset/"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/citrus-farm.yaml"
PAGE_URL="https://ucr-robotics.github.io/Citrus-Farm-Dataset/"
STRIDE=26
PLAN_ROWS=806
PLAN_BYTES=793041192
PLAN_SHA256="cc8530b5af8adc14677722291bfb684863e984d701da620e08093aac3f82338e"
UA="openzl-public-datasets-citrusfarm-adk/1.0"
CURL=(curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors --user-agent "$UA")

mkdir -p "$DL/meta" "$DL/index" "$DL/chunks" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" self-test

# 1. Listing: pinned Size + ETag per bag.
"${CURL[@]}" --max-time 120 -o "$DL/meta/listing.xml.part" "$LIST_URL"
python3 -I - "$DL/meta/listing.xml.part" "$PINS" <<'PY'
import re, sys
xml = open(sys.argv[1], encoding="utf-8").read()
if "<IsTruncated>false</IsTruncated>" not in xml:
    sys.exit("FATAL: S3 listing truncated or malformed")
objs = {}
for m in re.finditer(r"<Contents>(.*?)</Contents>", xml, re.S):
    body = m.group(1)
    key = re.search(r"<Key>(.*?)</Key>", body).group(1)
    etag = re.search(r"<ETag>(.*?)</ETag>", body).group(1).replace("&quot;", "").replace('"', "")
    size = int(re.search(r"<Size>(\d+)</Size>", body).group(1))
    objs[key] = (size, etag)
lines = open(sys.argv[2]).read().split("\n")[1:]
bad = 0
for line in filter(None, lines):
    seq, key, size, etag = line.split("\t")[:4]
    got = objs.get("citrus-farm-dataset/" + key)
    if got != (int(size), etag):
        print("FATAL: %s listing %r != pinned (%s, %s)" % (key, got, size, etag)); bad += 1
    else:
        print("pin ok %s size=%s etag=%s" % (key, size, etag))
adk = sorted(k for k in objs if "/adk_" in k and k.endswith(".bag"))
if len(adk) != 8:
    print("FATAL: expected 8 ADK bags in listing, found %d" % len(adk)); bad += 1
sys.exit(1 if bad else 0)
PY
mv "$DL/meta/listing.xml.part" "$DL/meta/listing.xml"

# 2. License evidence.
"${CURL[@]}" --max-time 120 -o "$DL/meta/citrus-farm.yaml" "$REGISTRY_URL"
grep -q "License: Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)" "$DL/meta/citrus-farm.yaml" \
  || { echo "FATAL: registry YAML no longer states CC BY-SA 4.0" >&2; exit 1; }
"${CURL[@]}" --max-time 120 -o "$DL/meta/project_page.html" "$PAGE_URL"
python3 -I - "$DL/meta/project_page.html" <<'PY'
import html, re, sys
t = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", open(sys.argv[1], encoding="utf-8").read())))
want = "CitrusFarm dataset is released under the Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)"
if want not in t:
    sys.exit("FATAL: project page license statement changed")
print("license ok: " + want)
PY

# 3. Bag headers and index tails.
tail -n +2 "$PINS" | while IFS=$'\t' read -r seq key size etag index_pos chunk_count tconn tmsgs; do
  stem="$(basename "$key" .bag)"
  head_f="$DL/index/$stem.head"
  tail_f="$DL/index/$stem.tail"
  json_f="$DL/index/$stem.json"
  if [ ! -f "$head_f" ] || [ "$(stat -c %s "$head_f")" != 8192 ]; then
    "${CURL[@]}" --max-time 120 --max-filesize 9000 -r 0-8191 -o "$head_f.part" "$BASE/$key"
    [ "$(stat -c %s "$head_f.part")" = 8192 ] || { echo "FATAL: $key head range size" >&2; exit 1; }
    mv "$head_f.part" "$head_f"
  fi
  hdr="$(python3 -I "$TOOL" header --file "$head_f")"
  python3 -I -c 'import json,sys; h=json.loads(sys.argv[1]); assert (h["index_pos"],h["chunk_count"])==(int(sys.argv[2]),int(sys.argv[3])), ("header drift", h)' \
    "$hdr" "$index_pos" "$chunk_count" || { echo "FATAL: $key bag header drift: $hdr" >&2; exit 1; }
  tail_len=$((size - index_pos))
  if [ ! -f "$tail_f" ] || [ "$(stat -c %s "$tail_f")" != "$tail_len" ]; then
    "${CURL[@]}" --max-time 600 --speed-limit 1024 --speed-time 120 --max-filesize $((tail_len + 1024)) \
      -r "$index_pos-$((size - 1))" -o "$tail_f.part" "$BASE/$key"
    [ "$(stat -c %s "$tail_f.part")" = "$tail_len" ] || { echo "FATAL: $key index tail size" >&2; exit 1; }
    mv "$tail_f.part" "$tail_f"
  fi
  python3 -I "$TOOL" index --head "$head_f" --tail "$tail_f" --size "$size" --seq "$seq" --bag "$key" --out "$json_f"
  python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); assert (d["thermal_conn"],d["thermal_messages"])==(int(sys.argv[2]),int(sys.argv[3])), "index drift"' \
    "$json_f" "$tconn" "$tmsgs" || { echo "FATAL: $key index drift" >&2; exit 1; }
done

# 4. Plan (bag order as in bags.tsv).
mapfile -t INDEXES < <(tail -n +2 "$PINS" | cut -f2 | xargs -n1 basename | sed "s|\.bag$|.json|; s|^|$DL/index/|")
python3 -I "$TOOL" plan --indexes "${INDEXES[@]}" --stride "$STRIDE" --out "$DL/plan.tsv"
got_sha="$(sha256sum "$DL/plan.tsv" | cut -d' ' -f1)"
[ "$got_sha" = "$PLAN_SHA256" ] || { echo "FATAL: plan sha256 $got_sha != pinned $PLAN_SHA256" >&2; exit 1; }
rows="$(tail -n +2 "$DL/plan.tsv" | wc -l)"
bytes="$(tail -n +2 "$DL/plan.tsv" | awk -F'\t' '{s += $5 - $4 + 1} END {print s}')"
[ "$rows" = "$PLAN_ROWS" ] && [ "$bytes" = "$PLAN_BYTES" ] || { echo "FATAL: plan rows=$rows bytes=$bytes" >&2; exit 1; }
echo "plan ok rows=$rows bytes=$bytes sha256=$got_sha"

# 5. Chunk ranges.
n=0; fetched=0
while IFS=$'\t' read -r seq key cidx start end tconn; do
  n=$((n + 1))
  stem="$(basename "$key" .bag)"
  out="$DL/chunks/$(printf '%s_%s_c%05d.chunk' "$seq" "$stem" "$cidx")"
  len=$((end - start + 1))
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$len" ] \
      && python3 -I "$TOOL" check-chunk --file "$out" --conn "$tconn" --size "$len" >/dev/null; then
    continue
  fi
  ok=0
  for attempt in 1 2 3 4 5; do
    rm -f "$out.part"
    if "${CURL[@]}" --speed-limit 1024 --speed-time 120 --max-filesize $((len + 1024)) \
        -r "$start-$end" -o "$out.part" "$BASE/$key" \
        && python3 -I "$TOOL" check-chunk --file "$out.part" --conn "$tconn" --size "$len" >/dev/null; then
      ok=1; break
    fi
    echo "retry $out attempt=$attempt" >&2
    sleep $((attempt * 10))
  done
  [ "$ok" = 1 ] || { echo "FATAL: chunk range $key $start-$end failed fetch or validation" >&2; exit 1; }
  mv "$out.part" "$out"
  fetched=$((fetched + 1))
  if [ $((n % 50)) = 0 ]; then echo "[$(date -Is)] chunks $n/$rows (fetched this run: $fetched)"; fi
done < <(tail -n +2 "$DL/plan.tsv")

have="$(find "$DL/chunks" -name '*.chunk' | wc -l)"
[ "$have" = "$PLAN_ROWS" ] || { echo "FATAL: $have chunk files present, expected $PLAN_ROWS" >&2; exit 1; }
du -sb "$DL" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID chunks=$have fetched_this_run=$fetched"
