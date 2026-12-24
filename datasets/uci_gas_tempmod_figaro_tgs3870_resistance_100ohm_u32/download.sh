#!/usr/bin/env bash
# Fetch the UCI ML Repository dataset 487 (Gas sensor array temperature
# modulation) archive plus its API metadata and dataset page (license check).
#
# The UCI static server ignores HTTP Range requests (always 200 + full body),
# so resuming with curl -C - is impossible: on any failure the partial file is
# deleted and the whole 183,298,753-byte zip is refetched. Transfers are bounded
# by a stall detector (--speed-limit/--speed-time), never by --max-time.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="uci_gas_tempmod_figaro_tgs3870_resistance_100ohm_u32"
ZIP_URL="https://archive.ics.uci.edu/static/public/487/gas+sensor+array+temperature+modulation.zip"
API_URL="https://archive.ics.uci.edu/api/dataset?id=487"
PAGE_URL="https://archive.ics.uci.edu/dataset/487/gas+sensor+array+temperature+modulation"
EXPECTED_ZIP_BYTES=183298753
# Pinned after the first driver-run download (the server sends no
# Content-Length/ETag and ignores Range, so the hash could not be probed
# without a full fetch). Empty = trust-on-first-use with full structural and
# CRC validation; the observed hash is logged.
EXPECTED_ZIP_SHA256="cb5ce4a6af1a51b933d1979952d7845f0e9baac54e15a81a1e3599e8b85905d4"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-collection/1.0 (uci-487 recipe)"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# --- small metadata: API record and dataset page (license) ---
fetch_small() {
  local url="$1" out="$2"
  rm -f "$out.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 5000000 --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}
fetch_small "$API_URL" "$DOWNLOAD_DIR/uci_api_dataset_487.json"
fetch_small "$PAGE_URL" "$DOWNLOAD_DIR/uci_dataset_487_page.html"

python3 -I - "$DOWNLOAD_DIR/uci_api_dataset_487.json" "$DOWNLOAD_DIR/uci_dataset_487_page.html" <<'PY'
import json, re, sys
api = json.load(open(sys.argv[1], encoding="utf-8"))
d = api.get("data") or {}
if d.get("uci_id") != 487:
    sys.exit("FATAL: API record is not UCI dataset 487")
if d.get("dataset_doi") != "10.24432/C5S302":
    sys.exit(f"FATAL: unexpected DOI {d.get('dataset_doi')!r}")
info = d.get("additional_info") or {}
var = re.sub(r"\s+", " ", info.get("variable_info") or "")
if "R1-R7 correspond to FIGARO TGS 3870 A-04" not in var or "R8-R14 correspond to FIS SB-500-12" not in var:
    sys.exit("FATAL: API variable_info no longer documents R1-R7 = TGS 3870-A04")
if "13 text files" not in var:
    sys.exit("FATAL: API variable_info no longer documents 13 day files")
page = open(sys.argv[2], encoding="utf-8", errors="replace").read()
if "Creative Commons Attribution 4.0 International" not in page:
    sys.exit("FATAL: dataset page does not show the CC BY 4.0 license")
if "creativecommons.org/licenses/by/4.0" not in page:
    print("note: dataset page lacks the explicit legalcode link (license name present)")
text = (info.get("summary") or "") + var
if re.search(r"exclusively|research purposes only|non-?commercial", text, re.I):
    sys.exit("FATAL: metadata now carries a usage restriction")
print("metadata_ok uci_id=487 doi=10.24432/C5S302 license=CC-BY-4.0")
PY

# --- main archive (no Range support: whole-file refetch on failure) ---
ZIP="$DOWNLOAD_DIR/gas_sensor_array_temperature_modulation.zip"
zip_ok() {
  [ -s "$ZIP" ] || return 1
  [ "$(wc -c < "$ZIP" | tr -d ' ')" = "$EXPECTED_ZIP_BYTES" ] || return 1
  if [ -n "$EXPECTED_ZIP_SHA256" ]; then
    printf '%s  %s\n' "$EXPECTED_ZIP_SHA256" "$ZIP" | sha256sum --check --status || return 1
  fi
  return 0
}

if zip_ok && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit path=$ZIP"
else
  rm -f "$ZIP"
  ok=0
  for attempt in 1 2 3 4 5 6; do
    rm -f "$ZIP.part"
    echo "downloading attempt=$attempt url=$ZIP_URL expected_bytes=$EXPECTED_ZIP_BYTES"
    if curl --fail --location --silent --show-error \
         --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
         --max-filesize 250000000 --user-agent "$UA" \
         --output "$ZIP.part" "$ZIP_URL"; then
      got="$(wc -c < "$ZIP.part" | tr -d ' ')"
      if [ "$got" = "$EXPECTED_ZIP_BYTES" ]; then
        mv "$ZIP.part" "$ZIP"
        ok=1
        break
      fi
      echo "size mismatch on attempt $attempt: got=$got expected=$EXPECTED_ZIP_BYTES" >&2
    else
      echo "curl failed on attempt $attempt" >&2
    fi
    rm -f "$ZIP.part"
    sleep $((attempt * 10))
  done
  [ "$ok" = 1 ] || { echo "FATAL: could not fetch $ZIP_URL" >&2; exit 1; }
fi

zip_ok || { echo "FATAL: archive size/sha256 mismatch" >&2; rm -f "$ZIP"; exit 1; }
observed_sha="$(sha256sum "$ZIP" | cut -d' ' -f1)"
echo "archive_sha256=$observed_sha bytes=$EXPECTED_ZIP_BYTES"
[ -n "$EXPECTED_ZIP_SHA256" ] || echo "note: sha256 not pinned yet (trust-on-first-use); pin archive_sha256 above"

# Semantic validation: outer/inner zip structure, every member CRC, 13 day CSVs,
# exact 20-column header in each.
python3 -I "$RECIPE_DIR/scripts/tempmod.py" check-archive --zip "$ZIP" || {
  echo "FATAL: archive failed semantic validation; deleting" >&2; rm -f "$ZIP"; exit 1; }

echo "[$(date -Is)] download done dataset=$DATASET_ID"
