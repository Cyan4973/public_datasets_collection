#!/usr/bin/env bash
# Fetch the 125 pinned Hinode EIS level-0 files (eis_l0_*.fits.gz, one study/raster
# execution each) listed in sources.tsv from the anonymous NASA GSFC HelioCloud bucket
# (gov-nasa-hdrl-data1, sdac/hinode/eis/level0/), plus, best effort, the rights and
# keyword-definition evidence. The bucket is NOT crawled here; scripts/discover.py
# documents how the files were chosen. Every file is validated (size, MD5/ETag, SHA-1,
# full gzip CRC, FITS structure, pinned regime and window) before it is kept.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_heliocloud_hinode_eis_l0_fexii195_window_dn_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
FITS_DIR="$DOWNLOAD_DIR/fits"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
BUCKET_URL="https://gov-nasa-hdrl-data1.s3.amazonaws.com"
EXPECTED_FILES=125
EXPECTED_BYTES=783975716
UA="openzl-public-datasets-hinode-eis/1.0"

mkdir -p "$FITS_DIR" "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Inventory sanity: counts, total size, key shape, filename = key basename, checksum shapes.
SOURCES="$SOURCES" EXPECTED_FILES="$EXPECTED_FILES" EXPECTED_BYTES="$EXPECTED_BYTES" python3 -I - <<'PY'
import csv, os, re
rows = list(csv.DictReader(open(os.environ["SOURCES"], newline=""), delimiter="\t"))
key_re = re.compile(r"^sdac/hinode/eis/level0/(\d{4})/(\d{2})/(\d{2})/(eis_l0_\1\2\3_\d{6}\.fits\.gz)$")
if len(rows) != int(os.environ["EXPECTED_FILES"]) or len({r["filename"] for r in rows}) != len(rows):
    raise SystemExit("pinned source count changed or duplicated")
if sum(int(r["size_bytes"]) for r in rows) != int(os.environ["EXPECTED_BYTES"]):
    raise SystemExit("pinned aggregate size changed")
for r in rows:
    m = key_re.match(r["key"])
    if not m or m.group(4) != r["filename"] or m.group(1) != r["year"]:
        raise SystemExit(f"unsafe or malformed pinned key: {r['key']}")
    if not re.fullmatch(r"[0-9a-f]{32}(-\d+)?", r["etag"]) or not re.fullmatch(r"[A-Za-z0-9+/]{27}=", r["sha1_b64"]):
        raise SystemExit(f"malformed checksum pin for {r['filename']}")
print(f"source_inventory=ok files={len(rows)} years={len({r['year'] for r in rows})} "
      f"bytes={sum(int(r['size_bytes']) for r in rows)}")
PY

# Rights / keyword evidence (best effort, warn-only).
fetch_evidence() {
  local url="$1" out="$2" phrase="$3"
  if curl --fail --silent --show-error --location --retry 2 --retry-delay 3 \
    --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
    --output "$out.part" "$url"; then
    mv "$out.part" "$out"
    if grep -qai "$phrase" "$out"; then
      echo "evidence_ok url=$url phrase='$phrase' sha256=$(sha256sum "$out" | awk '{print $1}')"
    else
      echo "WARNING evidence fetched but the phrase '$phrase' was not found; review $out"
    fi
  else
    rm -f "$out.part"
    echo "WARNING evidence_unavailable url=$url (transport failure); rights rest on the manifest citation"
  fi
}
fetch_evidence "https://hinode-europe.iaa.csic.es/node/6.html" \
  "$DOWNLOAD_DIR/evidence/hinode_europe_data_archives.html" "no restriction on the use"
fetch_evidence "http://hinode.nao.ac.jp/en/for-researchers/analysis-guide/instruction-for-hinode-data-users/instruction-for-hinode-data-users.html" \
  "$DOWNLOAD_DIR/evidence/naoj_instruction_for_hinode_data_users.html" "no way of enforcing"
fetch_evidence "https://science.nasa.gov/researchers/science-data/science-information-policy/" \
  "$DOWNLOAD_DIR/evidence/nasa_smd_science_information_policy.html" "public trust"
fetch_evidence "http://hinode.nao.ac.jp/uploads/2016/04/22/SB_MW_Key13.pdf" \
  "$DOWNLOAD_DIR/evidence/SB_MW_Key13.pdf" "%PDF"

# Liveness: one-byte range GET on the first pinned object.
first_key="$(awk -F'\t' 'NR==2 {print $3}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$BUCKET_URL/$first_key"
echo "liveness_ok key=$first_key"

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'filename\tsize_bytes\tetag\tsha256\n' > "$plan.part"
count=0
bytes=0
fetched=0
while IFS='|' read -r filename key size_bytes etag; do
  target="$FITS_DIR/$filename"
  sha=""
  if [[ -s "$target" ]]; then
    if [[ "$(stat -c %s "$target")" != "$size_bytes" ]] \
      || ! sha="$(python3 -I "$CHECK" "$target" "$SOURCES" "$filename" </dev/null)"; then
      echo "stale_or_invalid_cache file=$filename; refetching"
      rm -f "$target"
    fi
  fi
  if [[ ! -s "$target" ]]; then
    if [[ -s "$target.part" ]] && (( $(stat -c %s "$target.part") > size_bytes )); then
      rm -f "$target.part"
    fi
    # A .part that already has the pinned size is validated as-is (resuming would 416).
    if [[ ! -s "$target.part" ]] || (( $(stat -c %s "$target.part") < size_bytes )); then
      curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize 45000000 \
        --user-agent "$UA" --output "$target.part" "$BUCKET_URL/$key" </dev/null
    fi
    actual="$(stat -c %s "$target.part")"
    if [[ "$actual" != "$size_bytes" ]]; then
      echo "FATAL size mismatch file=$filename expected=$size_bytes actual=$actual" >&2
      rm -f "$target.part"
      exit 1
    fi
    if ! sha="$(python3 -I "$CHECK" "$target.part" "$SOURCES" "$filename" </dev/null)"; then
      echo "FATAL semantic validation failed file=$filename" >&2
      rm -f "$target.part"
      exit 1
    fi
    mv "$target.part" "$target"
    fetched=$((fetched + 1))
  fi
  printf '%s\t%s\t%s\t%s\n' "$filename" "$size_bytes" "$etag" "$sha" >> "$plan.part"
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
  if (( count % 10 == 0 )); then
    echo "progress files=$count bytes=$bytes fetched_now=$fetched"
  fi
done < <(awk -F'\t' 'NR > 1 {print $2 "|" $3 "|" $4 "|" $5}' "$SOURCES")
mv "$plan.part" "$plan"

# Drop files in this recipe's own download directory that are no longer pinned.
while IFS= read -r stale; do
  echo "removing_unpinned file=$(basename "$stale")"
  rm -f "$stale"
done < <(SOURCES="$SOURCES" FITS_DIR="$FITS_DIR" python3 -I - <<'PY'
import csv, os
from pathlib import Path
pinned = {r["filename"] for r in csv.DictReader(open(os.environ["SOURCES"], newline=""), delimiter="\t")}
for p in sorted(Path(os.environ["FITS_DIR"]).glob("eis_l0_*")):
    if p.name.removesuffix(".part") not in pinned:
        print(p)
PY
)

if [[ "$count" != "$EXPECTED_FILES" || "$bytes" != "$EXPECTED_BYTES" ]]; then
  echo "FATAL unexpected selection totals files=$count bytes=$bytes (expected $EXPECTED_FILES / $EXPECTED_BYTES)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_now=$fetched"
