#!/usr/bin/env bash
# Fetch only the 12 pinned curves.csv ZIP members (local header + DEFLATE data)
# from the USGS ScienceBase S3 publish bucket for doi:10.5066/P14VGAV4, by exact
# HTTP byte range.  The whole ~1.9 GB per-Vs30 archives are never downloaded.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="usgs_nshm2023r2_conus_hazard_curve_afe_f64"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
MEMBERS_TSV="$RECIPE_DIR/members.tsv"
HELPER="$RECIPE_DIR/scripts/nshm_zip.py"
BASE_URL="https://prod-is-usgs-sb-prod-publish.s3.amazonaws.com/691dfb9ad4be02142cbce6d8"
ITEM_URL="https://www.sciencebase.gov/catalog/item/691dfb9ad4be02142cbce6d8?format=json"
TAIL_BYTES=65536
UA="openzl-public-datasets-nshm-hazard-curves/1.0"

mkdir -p "$DL_DIR/cd" "$DL_DIR/members" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. ScienceBase item record: identity, file list and sizes (small JSON).
item="$DL_DIR/sciencebase_item.json"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" -o "$item.part" "$ITEM_URL"
mv "$item.part" "$item"
python3 -I - "$item" "$MEMBERS_TSV" "$BASE_URL" <<'PY'
import csv, json, sys
item = json.load(open(sys.argv[1], encoding="utf-8"))
if item.get("id") != "691dfb9ad4be02142cbce6d8":
    raise SystemExit(f"unexpected ScienceBase item id {item.get('id')!r}")
if "CONUS 2023.R2 hazard curves" not in item.get("title", ""):
    raise SystemExit(f"unexpected item title {item.get('title')!r}")
files = {f.get("name"): f for f in item.get("files", [])}
rows = list(csv.DictReader(open(sys.argv[2], newline="", encoding="utf-8"), delimiter="\t"))
for zname, zbytes in sorted({(r["zip_name"], int(r["zip_bytes"])) for r in rows}):
    f = files.get(zname)
    if f is None:
        raise SystemExit(f"{zname} no longer listed on the ScienceBase item")
    if int(f.get("size") or 0) != zbytes:
        raise SystemExit(f"{zname} size changed: {f.get('size')} != {zbytes}")
    if f.get("publishedS3Uri") != f"{sys.argv[3]}/{zname}":
        raise SystemExit(f"{zname} publishedS3Uri changed: {f.get('publishedS3Uri')}")
print(f"sciencebase_item=ok files={len(files)} pinned_zips={len({r['zip_name'] for r in rows})}")
PY

# 2. Per archive: fetch the tail (EOCD + central directory) and cross-check pins.
for zip_name in $(awk -F'\t' 'NR>1{print $5}' "$MEMBERS_TSV" | sort -u); do
  tail_file="$DL_DIR/cd/$zip_name.tail"
  rm -f "$tail_file" "$tail_file.headers"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 300 --max-filesize $((TAIL_BYTES + 1)) --user-agent "$UA" \
    --range "-$TAIL_BYTES" --dump-header "$tail_file.headers" -o "$tail_file" "$BASE_URL/$zip_name"
  python3 -I "$HELPER" check-cd --members "$MEMBERS_TSV" --zip "$zip_name" \
    --tail "$tail_file" --headers "$tail_file.headers"
done

# 3. Fetch each member byte range with a resumable append loop.
#    (curl -C - cannot be combined with an explicit --range, so resumption is done
#    by requesting the remaining sub-range and appending each validated chunk.)
fetch_range() {
  local url="$1" start="$2" end="$3" out="$4"
  local total=$((end - start + 1)) have attempt chunk="$4.chunk" hdr="$4.chunk.headers"
  for attempt in $(seq 1 30); do
    have=$(stat -c %s "$out.part" 2>/dev/null || echo 0)
    if [ "$have" -eq "$total" ]; then return 0; fi
    if [ "$have" -gt "$total" ]; then echo "oversized partial, restarting"; rm -f "$out.part"; continue; fi
    rm -f "$chunk" "$hdr"
    echo "range attempt=$attempt bytes=$((start + have))-$end of $(basename "$out")"
    curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize $((total - have + 1)) --user-agent "$UA" \
      --range "$((start + have))-$end" --dump-header "$hdr" -o "$chunk" "$url" || echo "curl rc=$? (will resume)"
    if [ -s "$chunk" ]; then
      if python3 -I - "$hdr" "$((start + have))" <<'PY'
import re, sys
text = open(sys.argv[1], encoding="iso-8859-1").read()
block = [p for p in re.split(r"(?=^HTTP/)", text, flags=re.M) if p.strip()][-1]
ok = re.search(r"^HTTP/\S+\s+206", block, flags=re.M)
cr = re.search(r"^Content-Range:\s*bytes\s+(\d+)-", block, flags=re.I | re.M)
sys.exit(0 if ok and cr and int(cr.group(1)) == int(sys.argv[2]) else 1)
PY
      then
        cat "$chunk" >> "$out.part"
      else
        echo "response was not the requested 206 sub-range; discarding chunk"
      fi
    fi
    rm -f "$chunk" "$hdr"
    sleep 2
  done
  echo "FATAL: could not complete range for $out" >&2
  return 1
}

records="$DL_DIR/member_checks.jsonl"
: > "$records"
while IFS=$'\t' read -r -u 3 key _sc _vs _imt zip_name _zb _etag _name lho nl el cs _us _crc; do
  out="$DL_DIR/members/$key.zipmember"
  start=$lho
  end=$((lho + 30 + nl + el + cs - 1))
  if [ -s "$out" ] && python3 -I "$HELPER" check-member --members "$MEMBERS_TSV" --key "$key" --file "$out" >> "$records"; then
    echo "cache_hit member=$key"
    continue
  fi
  rm -f "$out"
  fetch_range "$BASE_URL/$zip_name" "$start" "$end" "$out"
  if ! python3 -I "$HELPER" check-member --members "$MEMBERS_TSV" --key "$key" --file "$out.part" >> "$records"; then
    echo "FATAL: member $key failed validation; removing partial" >&2
    rm -f "$out.part"
    exit 1
  fi
  mv "$out.part" "$out"
  echo "member_ok key=$key bytes=$((end - start + 1))"
done 3< <(tail -n +2 "$MEMBERS_TSV")

python3 -I - "$records" "$DL_DIR/download_manifest.json" "$MEMBERS_TSV" <<'PY'
import csv, json, sys
recs = [json.loads(l) for l in open(sys.argv[1], encoding="utf-8") if l.strip()]
keys = [r["key"] for r in csv.DictReader(open(sys.argv[3], newline="", encoding="utf-8"), delimiter="\t")]
by_key = {r["key"]: r for r in recs}
if sorted(by_key) != sorted(keys):
    raise SystemExit(f"member checks incomplete: {sorted(set(keys) - set(by_key))}")
json.dump(by_key, open(sys.argv[2], "w", encoding="utf-8"), indent=1, sort_keys=True)
print(f"download_manifest members={len(by_key)} bytes={sum(r['range_bytes'] for r in recs)}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
