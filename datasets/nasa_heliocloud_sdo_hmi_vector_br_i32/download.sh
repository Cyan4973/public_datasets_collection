#!/usr/bin/env bash
# Fetch the 13 pinned SDO/HMI 720 s vector-field radial component (Br) FITS files listed in
# sources.tsv (one QUALITY-0 frame per 1 January, 2011..2023) from the anonymous NASA GSFC
# HelioCloud bucket (gov-nasa-hdrl-data1, SDAC holdings), plus, best effort, the JSOC CC0 notice,
# the NASA SDO data rules page and the HelioCloud SDO product description as rights/provenance
# evidence. Only the B/*_Br_v1.fits files are fetched; Bp, Bt, the *_err files and the other
# products (M, V, Ic) are never touched.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_heliocloud_sdo_hmi_vector_br_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
FITS_DIR="$DOWNLOAD_DIR/fits"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
BUCKET_URL="https://gov-nasa-hdrl-data1.s3.amazonaws.com"
EXPECTED_FILES=13
EXPECTED_BYTES=289768320
SOURCES_SHA256="ec9b1d5db9f421ab1424016d4543c82c9869bb2fda9055186a4212580da31b07"
JSOC_POLICY_URL="http://jsoc.stanford.edu/JSOC_Data_Policy.html"
SDO_RULES_URL="https://sdo.gsfc.nasa.gov/data/rules.php"
HC_DESC_URL="$BUCKET_URL/sdac/sdo/HelioCloud_SDO_Descriptions.pdf"
UA="openzl-public-datasets-sdo-hmi-br/1.0"

mkdir -p "$FITS_DIR" "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Inventory sanity: pinned file hash, count, total size, key shape, Br-only, ETag shape.
if [[ "$(sha256sum "$SOURCES" | awk '{print $1}')" != "$SOURCES_SHA256" ]]; then
  echo "FATAL sources.tsv changed (sha256 mismatch); re-pin SOURCES_SHA256 deliberately" >&2
  exit 1
fi
SOURCES="$SOURCES" EXPECTED_FILES="$EXPECTED_FILES" EXPECTED_BYTES="$EXPECTED_BYTES" python3 - <<'PY'
import csv, os, re
rows = list(csv.DictReader(open(os.environ["SOURCES"], newline=""), delimiter="\t"))
if len(rows) != int(os.environ["EXPECTED_FILES"]) or len({r["key"] for r in rows}) != len(rows):
    raise SystemExit("pinned source count changed or duplicated")
if sum(int(r["size_bytes"]) for r in rows) != int(os.environ["EXPECTED_BYTES"]):
    raise SystemExit("pinned aggregate size changed")
for r in rows:
    d = r["date"]
    key_re = re.compile(rf"^sdac/sdo/hmi/{d}/B/sdo_hmi_h2_{d}T\d{{6}}_Br_v1\.fits$")
    if not key_re.match(r["key"]) or r["key"].rsplit("/", 1)[1] != r["filename"]:
        raise SystemExit(f"unsafe or malformed pinned key: {r['key']}")
    if not re.fullmatch(r"[0-9a-f]{32}(-[23])?", r["etag"]) or not (15_000_000 < int(r["size_bytes"]) < 30_000_000):
        raise SystemExit(f"malformed size/ETag pin for {r['filename']}")
    if r["quality"] != "0":
        raise SystemExit(f"pinned frame with nonzero QUALITY: {r['filename']}")
print(f"source_inventory=ok files={len(rows)} bytes={sum(int(r['size_bytes']) for r in rows)}")
PY

# Rights / provenance evidence (best effort, warn-only).
fetch_evidence() {
  local url="$1" out="$2" phrase="$3"
  if curl --fail --silent --show-error --location --retry 2 --retry-delay 3 \
    --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
    --output "$out.part" "$url"; then
    mv "$out.part" "$out"
    if [[ -z "$phrase" ]] || grep -qi "$phrase" "$out"; then
      echo "evidence_ok url=$url phrase='$phrase' sha256=$(sha256sum "$out" | awk '{print $1}')"
    else
      echo "WARNING evidence fetched but the phrase '$phrase' was not found; review $out"
    fi
  else
    rm -f "$out.part"
    echo "WARNING evidence_unavailable url=$url (transport failure); rights rest on the manifest citation and the per-file LICENSE card (comment 'CC0 1.0')"
  fi
}
fetch_evidence "$JSOC_POLICY_URL" "$DOWNLOAD_DIR/evidence/JSOC_Data_Policy.html" "CC0"
fetch_evidence "$SDO_RULES_URL" "$DOWNLOAD_DIR/evidence/sdo_data_rules.html" "not copyrighted"
fetch_evidence "$HC_DESC_URL" "$DOWNLOAD_DIR/evidence/HelioCloud_SDO_Descriptions.pdf" ""

# Liveness: one-byte range GET on the first pinned object.
first_key="$(awk -F'\t' 'NR==2 {print $2}' "$SOURCES")"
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
      || ! sha="$(python3 -B "$CHECK" "$target" "$SOURCES" "$filename" </dev/null)"; then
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
        --speed-limit 1024 --speed-time 120 --max-filesize 30000000 \
        --user-agent "$UA" --output "$target.part" "$BUCKET_URL/$key" </dev/null
    fi
    actual="$(stat -c %s "$target.part")"
    if [[ "$actual" != "$size_bytes" ]]; then
      echo "FATAL size mismatch file=$filename expected=$size_bytes actual=$actual" >&2
      rm -f "$target.part"
      exit 1
    fi
    if ! sha="$(python3 -B "$CHECK" "$target.part" "$SOURCES" "$filename" </dev/null)"; then
      echo "FATAL semantic validation failed file=$filename" >&2
      rm -f "$target.part"
      exit 1
    fi
    mv "$target.part" "$target"
    fetched=$((fetched + 1))
    echo "fetched file=$filename etag=$etag sha256=$sha"
  fi
  printf '%s\t%s\t%s\t%s\n' "$filename" "$size_bytes" "$etag" "$sha" >> "$plan.part"
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
done < <(awk -F'\t' 'NR > 1 {print $3 "|" $2 "|" $4 "|" $5}' "$SOURCES")
mv "$plan.part" "$plan"

# Drop FITS files in this recipe's own download directory that are no longer pinned.
while IFS= read -r stale; do
  echo "removing_unpinned file=$(basename "$stale")"
  rm -f "$stale"
done < <(SOURCES="$SOURCES" FITS_DIR="$FITS_DIR" python3 - <<'PY'
import csv, os
from pathlib import Path
pinned = {r["filename"] for r in csv.DictReader(open(os.environ["SOURCES"], newline=""), delimiter="\t")}
for p in sorted(Path(os.environ["FITS_DIR"]).glob("sdo_hmi_*")):
    if p.name.removesuffix(".part") not in pinned:
        print(p)
PY
)

if [[ "$count" != "$EXPECTED_FILES" || "$bytes" != "$EXPECTED_BYTES" ]]; then
  echo "FATAL unexpected selection totals files=$count bytes=$bytes (expected $EXPECTED_FILES / $EXPECTED_BYTES)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_now=$fetched"
