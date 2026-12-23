#!/usr/bin/env bash
# Download the 17 pinned Landsat-5 TM Collection-1 Level-1 (L1TP, Tier 1)
# scenes listed in $RECIPE_DIR/sources.tsv from the Google Cloud public bucket
# gcp-public-data-landsat: per scene only the band-6 thermal GeoTIFF
# (<product>_B6.TIF) and the small metadata file (<product>_MTL.txt).
#
# sources.tsv was resolved by discover.sh on 2026-12-22 (metadata-only GCS
# listings + candidate MTLs, mechanical cloud-cover rule) and pins per object
# the exact size, GCS md5Hash and generation. Collection 1 is deprecated by
# USGS, so a changed or missing object is fatal rather than silently replaced.
#
# Validation before a file is accepted: exact size, GCS md5 (base64), MTL
# semantic check (Landsat-5 TM, L1TP, T1, collection 01, path/row/date,
# QUANTIZE_CAL 1..255, thermal grid = pinned), and for B6 the TIFF structure
# (classic LE, 1 IFD, uint8, 1 sample, LZW, tiled) plus a full decode of every
# tile with dimensions equal to the MTL THERMAL_LINES/SAMPLES.
# Network I/O is curl only; Python only validates.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gcp_landsat_c1_tm_b6_thermal_dn_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SCENE_DIR="$DOWNLOAD_DIR/scenes"
RIGHTS_DIR="$DOWNLOAD_DIR/rights"
mkdir -p "$LOG_DIR" "$SCENE_DIR" "$RIGHTS_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

UA="openzl-public-datasets/1.0 ($DATASET_ID)"
BUCKET_URL="https://storage.googleapis.com/gcp-public-data-landsat"
PINNED="$RECIPE_DIR/sources.tsv"
TIFF="$RECIPE_DIR/scripts/tm_b6_tiff.py"
MTL="$RECIPE_DIR/scripts/mtl.py"
RIGHTS_CHECK="$RECIPE_DIR/scripts/rights_check.py"
EXPECTED_SCENES=17
EXPECTED_BYTES=128657540   # 17 B6.TIF + 17 MTL.txt
export PYTHONDONTWRITEBYTECODE=1

# Parsers are self-tested on synthetic input first.
python3 "$TIFF" selftest

[ -f "$PINNED" ] || { echo "FATAL: missing pinned plan $PINNED" >&2; exit 1; }
python3 - "$PINNED" "$EXPECTED_SCENES" "$EXPECTED_BYTES" <<'PY'
import csv, re, sys
path, want_scenes, want_bytes = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
header = ["site_id", "wrs_path", "wrs_row", "target_months", "label", "product_id", "n_candidates", "cloud_cover",
          "sun_elevation", "date_acquired", "thermal_lines", "thermal_samples", "b6_size", "b6_md5_b64",
          "b6_generation", "mtl_size", "mtl_md5_b64", "mtl_generation"]
with open(path, encoding="utf-8", newline="") as fh:
    reader = csv.reader(fh, delimiter="\t")
    if next(reader) != header:
        raise SystemExit("FATAL: sources.tsv header changed")
    rows = [dict(zip(header, r)) for r in reader if r]
total = 0
for r in rows:
    if any(v == "" for v in r.values()):
        raise SystemExit(f"FATAL: empty field in {r['site_id']}")
    pid = r["product_id"]
    if not re.fullmatch(rf"LT05_L1TP_{r['wrs_path']}{r['wrs_row']}_(\d{{8}})_\d{{8}}_01_T1", pid):
        raise SystemExit(f"FATAL: {pid} is not a Landsat-5 TM C1 L1TP T1 product of {r['wrs_path']}/{r['wrs_row']}")
    if pid[21:23] not in r["target_months"].split(","):
        raise SystemExit(f"FATAL: {pid} outside target months {r['target_months']}")
    if not float(r["cloud_cover"]) <= 10.0:
        raise SystemExit(f"FATAL: {pid} violates the cloud rule")
    for k in ("b6_md5_b64", "mtl_md5_b64"):
        if not re.fullmatch(r"[A-Za-z0-9+/]{22}==", r[k]):
            raise SystemExit(f"FATAL: {pid} malformed {k}")
    if not (1_000_000 <= int(r["b6_size"]) <= 40_000_000 and 2_000 <= int(r["mtl_size"]) <= 50_000):
        raise SystemExit(f"FATAL: {pid} implausible sizes")
    total += int(r["b6_size"]) + int(r["mtl_size"])
if len({(r["wrs_path"], r["wrs_row"]) for r in rows}) != len(rows) or len({r["site_id"] for r in rows}) != len(rows):
    raise SystemExit("FATAL: duplicate site or path/row")
if (len(rows), total) != (want_scenes, want_bytes):
    raise SystemExit(f"FATAL: plan has {len(rows)} scenes/{total} bytes, pinned {want_scenes}/{want_bytes}")
print(f"plan_ok scenes={len(rows)} bytes={total}")
PY
cp "$PINNED" "$DOWNLOAD_DIR/download_plan.tsv"

# ---- rights / provenance evidence (blocking; before any raster transfer) ---
# Grant documents (at least one must pass): the USGS data policy page (often
# 403 to curl from usgs.gov's WAF) or the USGS-managed AWS Open Data Registry
# "USGS Landsat" entry. Provenance (optional): the Google Cloud public
# datasets page naming the bucket as USGS/NASA Landsat Collection 1.
fetch_doc() {  # fetch_doc <kind> <file> <url>...
  local kind="$1" name="$2" out url code
  shift 2
  out="$RIGHTS_DIR/$name"
  if [ -s "$out" ] && [ -s "$out.url" ] && python3 "$RIGHTS_CHECK" "$kind" "$out" > /dev/null; then
    echo "rights_reuse $name"
    return 0
  fi
  for url in "$@"; do
    rm -f "$out.part"
    if code="$(curl --globoff -fsSL --retry 2 --retry-all-errors --retry-delay 5 --connect-timeout 20 --max-time 60 \
        --max-filesize 20000000 -A "$UA" -o "$out.part" -w '%{http_code} %{url_effective}' "$url")" \
        && python3 "$RIGHTS_CHECK" "$kind" "$out.part"; then
      mv "$out.part" "$out"
      printf '%s\t%s\n' "$url" "$code" > "$out.url"
      return 0
    fi
    echo "WARN: $kind document not captured from $url (${code:-no response})" >&2
    rm -f "$out.part"
  done
  return 1
}
grants=0
fetch_doc usgs usgs_data_policy.html \
  "https://www.usgs.gov/emergency-operations-portal/data-policy" \
  "https://www.usgs.gov/core-science-systems/hdds/data-policy" && grants=$((grants + 1)) || true
fetch_doc aws usgs_landsat_open_data_registry.txt \
  "https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/usgs-landsat.yaml" \
  "https://registry.opendata.aws/usgs-landsat/" && grants=$((grants + 1)) || true
fetch_doc gcp gcp_public_datasets_landsat.html \
  "https://cloud.google.com/storage/docs/public-datasets/landsat" || echo "note: GCP provenance page not captured"
if [ "$grants" -lt 1 ]; then
  echo "FATAL: no grant document (USGS data policy or USGS Landsat registry entry) passed its check" >&2
  exit 1
fi
printf 'file\tkind\turl\thttp\tsize_bytes\tsha256\n' > "$DOWNLOAD_DIR/rights_receipts.tsv.tmp"
for entry in usgs_data_policy.html:usgs usgs_landsat_open_data_registry.txt:aws gcp_public_datasets_landsat.html:gcp; do
  name="${entry%%:*}"; kind="${entry##*:}"; f="$RIGHTS_DIR/$name"
  [ -s "$f" ] || continue
  IFS=$'\t' read -r url code < "$f.url"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$name" "$kind" "$url" "${code%% *}" "$(stat -c %s "$f")" \
    "$(sha256sum "$f" | cut -d ' ' -f1)" >> "$DOWNLOAD_DIR/rights_receipts.tsv.tmp"
done
mv "$DOWNLOAD_DIR/rights_receipts.tsv.tmp" "$DOWNLOAD_DIR/rights_receipts.tsv"
cat "$DOWNLOAD_DIR/rights_receipts.tsv"

# ---- scenes -----------------------------------------------------------------
md5_b64() {
  python3 -c 'import base64,hashlib,sys
h=hashlib.md5()
with open(sys.argv[1],"rb") as f:
    for c in iter(lambda: f.read(1<<20), b""): h.update(c)
print(base64.b64encode(h.digest()).decode())' "$1"
}

# file_ok <file> <kind B6|MTL> <size> <md5> <product> <lines> <samples>
file_ok() {
  local f="$1" kind="$2" size="$3" md5="$4" pid="$5" lines="$6" samples="$7" got
  [ -f "$f" ] || return 1
  [ "$(stat -c %s "$f")" = "$size" ] || { echo "size mismatch $f" >&2; return 1; }
  [ "$(md5_b64 "$f")" = "$md5" ] || { echo "md5 mismatch $f" >&2; return 1; }
  if [ "$kind" = MTL ]; then
    python3 "$MTL" check "$f" "$pid" > "$f.check.json.tmp" || { rm -f "$f.check.json.tmp"; return 1; }
    got="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["thermal_lines"], d["thermal_samples"])' "$f.check.json.tmp")"
  else
    python3 "$TIFF" validate "$f" > "$f.check.json.tmp" || { rm -f "$f.check.json.tmp"; return 1; }
    got="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["height"], d["width"])' "$f.check.json.tmp")"
  fi
  if [ "$got" != "$lines $samples" ]; then
    echo "grid $got != pinned $lines $samples for $f" >&2
    rm -f "$f.check.json.tmp"
    return 1
  fi
  mv "$f.check.json.tmp" "$f.check.json"
}

fetched=0
cached=0
while IFS=$'\t' read -r site wpath wrow months label pid ncand cloud sun date lines samples b6_size b6_md5 b6_gen mtl_size mtl_md5 mtl_gen; do
  [ "$site" != "site_id" ] || continue
  for kind in MTL B6; do
    if [ "$kind" = MTL ]; then suffix=MTL.txt; size=$mtl_size; md5=$mtl_md5
    else suffix=B6.TIF; size=$b6_size; md5=$b6_md5; fi
    out="$SCENE_DIR/${pid}_$suffix"
    url="$BUCKET_URL/LT05/01/$wpath/$wrow/$pid/${pid}_$suffix"
    if [ "${FORCE_DOWNLOAD:-0}" != 1 ] && file_ok "$out" "$kind" "$size" "$md5" "$pid" "$lines" "$samples" 2>/dev/null; then
      cached=$((cached + 1))
      echo "cache_hit site=$site file=${pid}_$suffix"
      continue
    fi
    rm -f "$out" "$out.check.json"
    part="$out.part"
    for attempt in 1 2 3 4; do
      have=0; [ -f "$part" ] && have="$(stat -c %s "$part")"
      [ "$have" -le "$size" ] || { rm -f "$part"; have=0; }
      if [ "$have" -lt "$size" ]; then
        echo "fetch site=$site file=${pid}_$suffix bytes=$size resume_from=$have attempt=$attempt"
        curl --globoff -fL -C - --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
          --speed-limit 1024 --speed-time 120 -A "$UA" -sS -o "$part" "$url" \
          || echo "WARN: curl exited non-zero for ${pid}_$suffix (partial kept for resume)" >&2
        have=0; [ -f "$part" ] && have="$(stat -c %s "$part")"
      fi
      if [ "$have" -eq "$size" ]; then
        if file_ok "$part" "$kind" "$size" "$md5" "$pid" "$lines" "$samples"; then
          mv "$part.check.json" "$out.check.json"
          mv "$part" "$out"
          break
        fi
        echo "WARN: complete ${pid}_$suffix failed validation (attempt $attempt); discarding" >&2
        rm -f "$part" "$part.check.json"
      fi
      sleep $((attempt * 10))
    done
    [ -f "$out" ] && [ -f "$out.check.json" ] || { echo "FATAL: no valid copy of ${pid}_$suffix (rerun resumes)" >&2; exit 1; }
    fetched=$((fetched + 1))
    echo "validated site=$site file=${pid}_$suffix bytes=$size md5=$md5"
  done
done < "$PINNED"

receipts="$DOWNLOAD_DIR/download_receipts.tsv"
printf 'site_id\tproduct_id\tfile\tsize_bytes\tmd5_b64\tsha256\n' > "$receipts.tmp"
count=0; total=0
while IFS=$'\t' read -r site wpath wrow months label pid ncand cloud sun date lines samples b6_size b6_md5 b6_gen mtl_size mtl_md5 mtl_gen; do
  [ "$site" != "site_id" ] || continue
  for spec in "B6.TIF:$b6_size:$b6_md5" "MTL.txt:$mtl_size:$mtl_md5"; do
    IFS=: read -r suffix size md5 <<< "$spec"
    f="$SCENE_DIR/${pid}_$suffix"
    printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$site" "$pid" "${pid}_$suffix" "$size" "$md5" "$(sha256sum "$f" | cut -d ' ' -f1)" >> "$receipts.tmp"
    count=$((count + 1)); total=$((total + size))
  done
done < "$PINNED"
mv "$receipts.tmp" "$receipts"
present="$(find "$SCENE_DIR" -maxdepth 1 -type f \( -name 'LT05_*_B6.TIF' -o -name 'LT05_*_MTL.txt' \) | wc -l | tr -d ' ')"
on_disk="$(find "$SCENE_DIR" -maxdepth 1 -type f \( -name 'LT05_*_B6.TIF' -o -name 'LT05_*_MTL.txt' \) -printf '%s\n' | awk '{s+=$1} END {print s+0}')"
if [ "$present" -ne "$count" ] || [ "$on_disk" -ne "$total" ] || [ "$total" -ne "$EXPECTED_BYTES" ]; then
  echo "FATAL: plan $count files/$total bytes, on disk $present files/$on_disk bytes, pinned $EXPECTED_BYTES" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count fetched=$fetched cached=$cached bytes=$total"
