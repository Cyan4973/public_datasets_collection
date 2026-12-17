#!/usr/bin/env bash
# Download the DfT/DVSA anonymised MOT test results for 2010
# (test_result_2010.txt.gz, 1,018,342,757 bytes), the MOT testing data user
# guide v5.1 and the data.gov.uk catalogue record that carries the licence.
#
# data.dft.gov.uk ignores Range requests and answers HEAD with 405, so the big
# file cannot be resumed: each attempt restarts from zero into a .part file
# with stall detection (--speed-limit/--speed-time), never a hard --max-time.
# Network I/O is curl only; Python (-I) only parses what curl fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dvsa_mot_test_odometer_mileage_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-dvsa-mot/1.0"

BASE="https://data.dft.gov.uk/anonymised-mot-test/test_data"
CKAN="https://ckan.publishing.service.gov.uk/api/action/package_show?id=e3939ef8-30c7-4ca8-9c7c-ad9475cc9b2f"

DATA_NAME="test_result_2010.txt.gz"
DATA_BYTES=1018342757
# sha256 of the static 2010 file (last catalogue update Feb 2024). Empty until
# the first driver download records it; then pinned here and in verify.sh.
DATA_SHA256="b3a730544a67bcf4dc98c1f083e9292e1c64af876a656658049dc9aa3d9bde04"

GUIDE_NAME="mot-testing-data-user-guide-v5.1.odt"
GUIDE_BYTES=73606
GUIDE_SHA256="af4739c48e4e172811110fdfe0d115391d68861d7cd4e14bc04f3d9987974ad2"

HEADER="test_id|vehicle_id|test_date|test_class_id|test_type|test_result|test_mileage|postcode_area|make|model|colour|fuel_type|cylinder_capacity|first_use_date"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

size_ok() { [[ -f "$1" ]] && [[ "$(stat -c %s "$1")" == "$2" ]]; }
sha_ok() {  # path bytes sha256 (empty sha256 = size only)
  size_ok "$1" "$2" || return 1
  [[ -z "$3" ]] && return 0
  printf '%s  %s\n' "$3" "$1" | sha256sum --check --status
}

small_get() {  # url output [extra curl args...]
  local url="$1" out="$2"
  shift 2
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 6 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
    --max-time 300 --user-agent "$UA" "$@" --output "$out.part" "$url" || return 1
  [[ -s "$out.part" ]] || return 1
  mv "$out.part" "$out"
}

# 1. Catalogue record: licence must still be the UK OGL and the 2010 file and
#    guide must still be listed resources of the dataset.
small_get "$CKAN" "$DOWNLOAD_DIR/package_show.json" --max-filesize 2000000 \
  || { echo "FATAL: cannot fetch data.gov.uk catalogue record" >&2; exit 1; }
python3 -I - "$DOWNLOAD_DIR/package_show.json" "$BASE/$DATA_NAME" "$BASE/$GUIDE_NAME" <<'PY'
import json
import sys

doc = json.load(open(sys.argv[1], encoding="utf-8"))
res = doc.get("result") or {}
if not doc.get("success") or res.get("name") != "anonymised_mot_test":
    raise SystemExit("FATAL: catalogue record is not the anonymised_mot_test package")
if res.get("license_id") != "uk-ogl":
    raise SystemExit(f"FATAL: licence changed: {res.get('license_id')!r} {res.get('license_title')!r}")
urls = {r.get("url") for r in res.get("resources", [])}
for need in sys.argv[2:]:
    if need not in urls:
        raise SystemExit(f"FATAL: catalogue no longer lists {need}")
print(f"license_validation=ok license_id={res['license_id']} title={res.get('license_title')!r} "
      f"publisher={(res.get('organization') or {}).get('title')!r} metadata_modified={res.get('metadata_modified')}")
PY

# 2. User guide (field definitions, km caveat). Small, sha256-pinned, then
#    content-checked inside the ODF zip.
guide="$DOWNLOAD_DIR/$GUIDE_NAME"
if ! sha_ok "$guide" "$GUIDE_BYTES" "$GUIDE_SHA256"; then
  small_get "$BASE/$GUIDE_NAME" "$guide" --max-filesize 5000000 \
    || { echo "FATAL: cannot fetch $GUIDE_NAME" >&2; exit 1; }
fi
sha_ok "$guide" "$GUIDE_BYTES" "$GUIDE_SHA256" || { echo "FATAL: $GUIDE_NAME size/sha256 mismatch" >&2; exit 1; }
python3 -I - "$guide" <<'PY'
import sys
import zipfile

text = zipfile.ZipFile(sys.argv[1]).read("content.xml").decode("utf-8")
for need in ("TESTMILEAGE INT UNSIGNED", "Mileage recorded at point of test", "kilometres rather than miles"):
    if need not in text:
        raise SystemExit(f"FATAL: user guide lacks {need!r}")
print("guide_validation=ok")
PY

# 3. The 2010 test-result file. No resume possible: restart from zero.
target="$DOWNLOAD_DIR/$DATA_NAME"
if sha_ok "$target" "$DATA_BYTES" "$DATA_SHA256"; then
  echo "cache_hit $DATA_NAME"
else
  rm -f "$target"
  attempt=0
  while :; do
    attempt=$((attempt + 1))
    if (( attempt > 8 )); then
      echo "FATAL: giving up on $DATA_NAME after 8 attempts" >&2
      exit 1
    fi
    rm -f "$target.part"
    echo "[$(date -Is)] fetch attempt=$attempt (full restart; server ignores Range)"
    if curl --fail --silent --show-error --location \
        --retry 3 --retry-delay 10 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$target.part" "$BASE/$DATA_NAME"; then
      if size_ok "$target.part" "$DATA_BYTES"; then
        break
      fi
      echo "size mismatch: got $(stat -c %s "$target.part") want $DATA_BYTES; retrying"
    else
      echo "curl exit for $DATA_NAME; retrying"
    fi
    sleep 15
  done
  mv "$target.part" "$target"
fi
sha_ok "$target" "$DATA_BYTES" "$DATA_SHA256" || { echo "FATAL: $DATA_NAME size/sha256 mismatch" >&2; exit 1; }
actual_sha="$(sha256sum "$target" | cut -d' ' -f1)"
echo "$actual_sha  $DATA_NAME" > "$DOWNLOAD_DIR/$DATA_NAME.sha256"
echo "data_checksum bytes=$DATA_BYTES sha256=$actual_sha pinned=${DATA_SHA256:-none}"

# 4. Semantic check: full gzip integrity, exact header, and the first rows are
#    14-field 2010 records with an integer-or-empty test_mileage.
gzip -t "$target" || { echo "FATAL: $DATA_NAME fails gzip integrity test" >&2; exit 1; }
echo "gzip_integrity=ok"
python3 -I - "$target" "$HEADER" <<'PY'
import gzip
import re
import sys

date_re = re.compile(rb"^2010-\d\d-\d\d$")
with gzip.open(sys.argv[1], "rb") as fh:
    header = fh.readline().rstrip(b"\r\n").decode("ascii")
    if header != sys.argv[2]:
        raise SystemExit(f"FATAL: unexpected header {header!r}")
    n = 0
    for line in fh:
        f = line.rstrip(b"\r\n").split(b"|")
        if len(f) != 14 or not date_re.match(f[2]) or not (f[6] == b"" or f[6].isdigit()):
            raise SystemExit(f"FATAL: malformed early row {line[:200]!r}")
        n += 1
        if n >= 100000:
            break
print(f"content_validation=ok header=exact rows_checked={n}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
