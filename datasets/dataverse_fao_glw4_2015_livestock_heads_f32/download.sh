#!/usr/bin/env bash
# Fetch the 16 pinned FAO GLW4 2015 head-count GeoTIFFs (8 species x {Aw, Da})
# from Harvard Dataverse, plus the 8 dataset-metadata JSONs used as licence
# evidence.
#
# Each GeoTIFF is fetched by datafile id through the Dataverse access API
# (which 303-redirects to a short-lived S3 URL), resumably with curl, and is
# accepted only if its size and MD5 equal the values pinned in sources.tsv
# (copied from the Dataverse dataset API). The metadata JSONs are re-checked
# for licence CC0-1.0 and for the pinned datafile id / filename / size / MD5 /
# unrestricted flag. Finally every TIFF's IFD and strip table are asserted and
# sample strips are LZW-decoded (scripts/glw4.py check-download).
#
# Not fetched: the 7_*_Ps (production-system) rasters, 8_Areakm.tif, the PNG
# previews, the metadata HTML, and every GLW4 2010 raster (native float64).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dataverse_fao_glw4_2015_livestock_heads_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
API_DIR="$DOWNLOAD_DIR/api"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"
BASE="https://dataverse.harvard.edu"

mkdir -p "$DOWNLOAD_DIR" "$API_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. Dataset metadata JSON (licence evidence and pinned file metadata), one per species DOI.
for doi in $(tail -n +2 "$RECIPE_DIR/sources.tsv" | cut -f4 | sort -u); do
  short="${doi##*/}"
  target="$API_DIR/$short.json"
  ok=0
  for attempt in 1 2 3 4 5; do
    if curl --globoff -fsSL --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 -A "$UA" \
        -o "$target.part" "$BASE/api/datasets/:persistentId/?persistentId=$doi"; then
      ok=1
      break
    fi
    echo "WARN metadata $doi attempt=$attempt failed"
    sleep $((attempt * 10))
  done
  [[ "$ok" == 1 ]] || { echo "FATAL: could not fetch metadata for $doi" >&2; exit 1; }
  mv "$target.part" "$target"
  echo "metadata $doi bytes=$(stat -c %s "$target")"
  sleep 2
done

python3 -I - "$RECIPE_DIR/sources.tsv" "$API_DIR" <<'PY'
import csv, json, sys
from pathlib import Path
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8"), delimiter="\t"))
api = Path(sys.argv[2])
for r in rows:
    j = json.loads((api / (r["doi"].rsplit("/", 1)[1] + ".json")).read_text(encoding="utf-8"))
    if j.get("status") != "OK":
        sys.exit(f"FATAL: {r['doi']}: API status {j.get('status')}")
    lv = j["data"]["latestVersion"]
    lic = lv.get("license") or {}
    if lic.get("rightsIdentifier") != "CC0-1.0" or "publicdomain/zero/1.0" not in str(lic.get("uri", "")):
        sys.exit(f"FATAL: {r['doi']}: licence is no longer CC0-1.0: {lic}")
    files = {str(f["dataFile"]["id"]): f for f in lv["files"]}
    f = files.get(r["datafile_id"])
    if f is None:
        sys.exit(f"FATAL: {r['doi']}: datafile {r['datafile_id']} not in latest version")
    df = f["dataFile"]
    got = (df["filename"], str(df["filesize"]), df.get("md5"), bool(f.get("restricted")))
    want = (r["filename"], r["filesize"], r["md5"], False)
    if got != want:
        sys.exit(f"FATAL: {r['doi']}: datafile {r['datafile_id']} metadata {got} != pinned {want}")
print(f"metadata ok: {len(rows)} pinned files, licence CC0-1.0 on all datasets")
PY

# 2. GeoTIFFs by datafile id, resumable, size + MD5 checked.
count=0
bytes=0
while IFS=$'\t' read -r method species code doi fid filename filesize md5 version; do
  [[ "$method" != "method" ]] || continue
  target="$DOWNLOAD_DIR/$filename"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$filesize" ]] \
      && [[ "$(md5sum "$target" | cut -d' ' -f1)" == "$md5" ]]; then
    echo "cache_hit $filename bytes=$filesize"
  else
    rm -f "$target"
    ok=0
    for attempt in 1 2 3 4 5 6; do
      echo "fetch $filename datafile=$fid attempt=$attempt"
      part_size=0
      [[ -f "$target.part" ]] && part_size="$(stat -c %s "$target.part")"
      if (( part_size > filesize )); then rm -f "$target.part"; fi
      if curl --globoff -fL -sS -C - --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 -A "$UA" \
          -o "$target.part" "$BASE/api/access/datafile/$fid"; then
        got="$(stat -c %s "$target.part")"
        if [[ "$got" == "$filesize" ]]; then
          if [[ "$(md5sum "$target.part" | cut -d' ' -f1)" == "$md5" ]]; then
            ok=1
            break
          fi
          echo "WARN $filename MD5 mismatch; restarting from scratch"
          rm -f "$target.part"
        else
          echo "WARN $filename got $got bytes, expected $filesize"
          (( got > filesize )) && rm -f "$target.part"
        fi
      fi
      sleep $((attempt * 10))
    done
    [[ "$ok" == 1 ]] || { echo "FATAL: could not fetch $filename (datafile $fid)" >&2; exit 1; }
    mv "$target.part" "$target"
    echo "ok $filename bytes=$filesize md5=$md5"
    sleep 3
  fi
  count=$((count + 1))
  bytes=$((bytes + filesize))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" == 16 ]] || { echo "FATAL: unexpected file count $count" >&2; exit 1; }
[[ "$bytes" == 113803622 ]] || { echo "FATAL: unexpected byte total $bytes" >&2; exit 1; }

# 3. Semantic validation: MD5/size again, classic LE TIFF, 4320x2160, BitsPerSample 32,
#    SampleFormat 3, LZW, Predictor 1, PlanarConfiguration 1, single IFD, GDAL_NODATA
#    parsing to float32 0xFF7FC99E (files spell it "-3.4e+038" or
#    "-3.39999999999999996e+38"), 1/12-degree pixel scale anchored at (-180, 90); sample strips must
#    LZW-decode to exactly one row each.
python3 -I "$RECIPE_DIR/scripts/glw4.py" check-download --data-dir "$DATA_ROOT" \
  --sources "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
