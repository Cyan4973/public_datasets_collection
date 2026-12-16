#!/usr/bin/env bash
# Download the two pinned CMIP6 GFDL-CM4 historical r1i1p1f1 SIday siconc gr2
# NetCDF4 files (dataset version v20180701; 1990-2009 and 2010-2014, together
# 104,120,488 bytes) from the anonymous esgf-world S3 bucket, plus the small
# license and provenance documents, and validate them.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cmip6_gfdl_cm4_historical_siday_siconc_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
DOC_DIR="$DOWNLOAD_DIR/docs"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

BUCKET_URL="https://esgf-world.s3.amazonaws.com"
PREFIX="CMIP6/CMIP/NOAA-GFDL/GFDL-CM4/historical/r1i1p1f1/SIday/siconc/gr2/v20180701"
# name|bytes|S3 multipart ETag (8 MiB parts; not a plain MD5)|sha256 (pinned after the first verified download, 2026-12-15)
FILES=(
  "siconc_SIday_GFDL-CM4_historical_r1i1p1f1_gr2_19900101-20091231.nc|83402421|2fb0a19b35403696d9d01f600b45d09f-10|c7a71d2b1cb6db13fe36fe7791d0a9de9cec20ce0a9e4508ed99c163dca3cb78"
  "siconc_SIday_GFDL-CM4_historical_r1i1p1f1_gr2_20100101-20141231.nc|20718067|9322f1c139384211527787515f2be37c-3|5d5249f8d1dbe2f5c1f815da95d2ad57293af17eb0beb0e90daebdfb04f3d8c5"
)
CVS_JSON_URL="https://raw.githubusercontent.com/WCRP-CMIP/CMIP6_CVs/main/CMIP6_source_id.json"
LICENSE_TABLE_URL="https://wcrp-cmip.github.io/CMIP6_CVs/docs/CMIP6_source_id_licenses.html"
TERMS_URL="https://pcmdi.llnl.gov/CMIP6/TermsOfUse/TermsOfUse6-2.html"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/cmip6.yaml"

mkdir -p "$DOWNLOAD_DIR" "$DOC_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch_small() {  # url dest max_bytes
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize "$3" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. License and provenance evidence (small documents, refreshed every run).
fetch_small "$CVS_JSON_URL" "$DOC_DIR/CMIP6_source_id.json" 5000000
fetch_small "$LICENSE_TABLE_URL" "$DOC_DIR/CMIP6_source_id_licenses.html" 2000000
fetch_small "$TERMS_URL" "$DOC_DIR/TermsOfUse6-2.html" 2000000
fetch_small "$REGISTRY_URL" "$DOC_DIR/cmip6.yaml" 200000
python3 -I - "$DOC_DIR" <<'PY'
import html
import json
import re
import sys
from pathlib import Path

doc = Path(sys.argv[1])


def text_of(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


cvs = json.loads(doc.joinpath("CMIP6_source_id.json").read_text(encoding="utf-8"))
entry = cvs["source_id"].get("GFDL-CM4")
if not entry:
    raise SystemExit("CMIP6_source_id.json lacks source_id GFDL-CM4")
info = entry.get("license_info", {})
if entry.get("institution_id") != ["NOAA-GFDL"] or info.get("id") != "CC BY 4.0":
    raise SystemExit(f"GFDL-CM4 CV entry unexpected: institution={entry.get('institution_id')} license_info={info}")
if "relaxed to CC BY 4.0" not in info.get("history", "") or "creativecommons.org/licenses/by/4.0" not in info.get("url", ""):
    raise SystemExit(f"GFDL-CM4 license_info lacks the CC BY 4.0 relaxation: {info}")
table = doc.joinpath("CMIP6_source_id_licenses.html").read_text(encoding="utf-8", errors="replace")
rows = []
for row in re.split(r"<tr[ >]", table):
    cells = [text_of(c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)]
    if cells and cells[0] == "GFDL-CM4":
        rows.append(cells)
if len(rows) != 1:
    raise SystemExit(f"license table holds {len(rows)} rows for source_id GFDL-CM4, expected 1")
cells = rows[0]
if cells[1] != "NOAA-GFDL" or "CC BY 4.0" not in cells or not any("relaxed to CC BY 4.0" in c for c in cells):
    raise SystemExit(f"GFDL-CM4 license row unexpected: {cells}")
terms = text_of(doc.joinpath("TermsOfUse6-2.html").read_text(encoding="utf-8", errors="replace"))
for needle in ("Creative Commons Attribution 4.0 International", "relaxed in October 2022"):
    if needle not in terms:
        raise SystemExit(f"CMIP6 Terms of Use page no longer contains {needle!r}")
yaml = doc.joinpath("cmip6.yaml").read_text(encoding="utf-8")
for needle in ("Name: Coupled Model Intercomparison Project 6", "ARN: arn:aws:s3:::esgf-world"):
    if needle not in yaml:
        raise SystemExit(f"AWS registry YAML no longer contains {needle!r}")
print(f"docs_validation=ok gfdl_cm4_license={info['id']!r} history={info['history']!r} "
      f"cv_version={cvs.get('version_metadata', {}).get('CV_collection_version')!r}")
PY

validate_file() {  # path bytes etag sha256
  python3 -I - "$1" "$2" "$3" "$4" <<'PY'
import hashlib
import sys
from pathlib import Path

path, size, etag, sha_pin = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4]
if path.stat().st_size != size:
    raise SystemExit(f"{path.name}: size {path.stat().st_size} != {size}")
part = 8 * 1024 * 1024
sha = hashlib.sha256()
digests = []
with path.open("rb") as fh:
    first = True
    while block := fh.read(part):
        if first and block[:9] != b"\x89HDF\r\n\x1a\n\x02":
            raise SystemExit(f"{path.name}: payload lacks the HDF5 superblock-v2 signature")
        first = False
        sha.update(block)
        digests.append(hashlib.md5(block).digest())
multipart = f"{hashlib.md5(b''.join(digests)).hexdigest()}-{len(digests)}"
if multipart != etag:
    raise SystemExit(f"{path.name}: multipart MD5 {multipart} != pinned ETag {etag}")
if sha_pin and sha.hexdigest() != sha_pin:
    raise SystemExit(f"{path.name}: sha256 {sha.hexdigest()} != pinned {sha_pin}")
print(f"file_validation=ok name={path.name} bytes={size} etag={multipart} sha256={sha.hexdigest()}")
PY
}

for spec in "${FILES[@]}"; do
  IFS='|' read -r name bytes etag sha <<<"$spec"
  url="$BUCKET_URL/$PREFIX/$name"
  target="$DOWNLOAD_DIR/$name"
  # 2. The object must still have the pinned size and ETag.
  headers="$(curl --fail --silent --show-error --location --head --max-time 60 --retry 5 --retry-all-errors "$url")"
  remote_len="$(printf '%s\n' "$headers" | tr -d '\r' | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  remote_etag="$(printf '%s\n' "$headers" | tr -d '\r' | awk 'tolower($1)=="etag:"{v=$2} END{print v}' | tr -d '"')"
  if [ "$remote_len" != "$bytes" ] || [ "$remote_etag" != "$etag" ]; then
    echo "FATAL: remote object $name changed: length=$remote_len etag=$remote_etag (pinned $bytes $etag)" >&2
    exit 1
  fi
  echo "remote_head=ok name=$name length=$remote_len etag=$remote_etag"
  # 3. Resumable, stall-bounded transfer into a .part file.
  if [ -f "$target" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    validate_file "$target" "$bytes" "$etag" "$sha"
    echo "cache_hit $target"
    continue
  fi
  rm -f "$target"
  part="$target.part"
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$bytes" ]; then
    rm -f "$part"
  fi
  for attempt in 1 2 3 4 5 6; do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    [ "$have" = "$bytes" ] && break
    echo "transfer name=$name attempt=$attempt resume_from=$have"
    if curl --fail --location --show-error --silent -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --output "$part" "$url"; then
      break
    fi
    sleep 10
  done
  if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" != "$bytes" ]; then
    echo "FATAL: transfer of $name incomplete ($(stat -c %s "$part" 2>/dev/null || echo 0) of $bytes bytes)" >&2
    exit 1
  fi
  if ! validate_file "$part" "$bytes" "$etag" "$sha"; then
    echo "FATAL: downloaded payload $name failed validation; removing it" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$target"
done

# 4. Semantic check: both files must decode as the expected GFDL-CM4 siconc
#    variable (global attributes incl. tracking_id, datatype, chunk layout,
#    fill message, complete chunk index, time axis, coordinates, and three
#    decoded days per file with the fixed fill mask and values in 0..100 %).
python3 -I "$RECIPE_DIR/scripts/siconc.py" check-source --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
