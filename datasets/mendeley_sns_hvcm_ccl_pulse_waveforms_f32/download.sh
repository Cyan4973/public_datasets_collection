#!/usr/bin/env bash
# Download the CCL subsystem waveform tensor of Mendeley Data kbbrw99vh8 v5
# ("Real Electronic Signal Data from Particle Accelerator Power Systems for
# Machine Learning Anomaly Detection", ORNL SNS HVCM, CC BY 4.0).
#
# Resources (all anonymous):
#   * public API record https://data.mendeley.com/public-api/datasets/kbbrw99vh8
#     (licence, version, per-file id/size/sha256).  Not hash-pinned because it
#     carries a per-call download_expiry_time; validated field by field.
#   * load_dataset.py (3,480 bytes, pinned sha256): the publisher's loader,
#     used only to confirm the 14 channel labels and the 400 ns sampling.
#   * CCL.npy (518,364,128 bytes, pinned sha256 from the API record), fetched
#     resumably into a .part file, then checked for size, sha256 and the NPY
#     header ('<f4', fortran_order False, shape (2057, 4500, 14), header length
#     read from bytes 8-9, data offset + 2057*4500*14*4 == file size).
# Not fetched: RFQ/DTL/SCL tensors (other modulator subsystems/set-points),
# the *_labels.npy pickles (object dtype, never unpickled) and sample_data.xlsx.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mendeley_sns_hvcm_ccl_pulse_waveforms_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API_URL="https://data.mendeley.com/public-api/datasets/kbbrw99vh8"
FILE_BASE="https://data.mendeley.com/public-files/datasets/kbbrw99vh8/files"
CCL_ID="36cb276a-8365-4632-9fa5-76b3208c085f"
CCL_BYTES=518364128
CCL_SHA256="80a142040755d88fe4bc35a4be0e9b6ac74c5694544af6fa4ae333a9455c579d"
LOADER_ID="9cc82fbf-88b7-4800-9831-8ea0124c983e"
LOADER_BYTES=3480
LOADER_SHA256="feeb831abb7ba1def6b827940ae6f2ea6b7edef5bda3063755abd783d5879b14"
UA="openzl-public-datasets/1.0 ($DATASET_ID)"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1

valid_file() {
  local file="$1" size="$2" sha="$3"
  [[ -f "$file" ]] || return 1
  [[ "$(stat -c %s "$file")" == "$size" ]] || return 1
  [[ "$(sha256sum "$file" | awk '{print $1}')" == "$sha" ]]
}

# ------------------------------------------------------------- API record
rm -f "$DOWNLOAD_DIR/api_record.json.part"
curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
  --connect-timeout 30 --max-time 300 --max-filesize 5000000 --user-agent "$UA" \
  --header "Accept: application/json" \
  --output "$DOWNLOAD_DIR/api_record.json.part" "$API_URL"
mv "$DOWNLOAD_DIR/api_record.json.part" "$DOWNLOAD_DIR/api_record.json"
python3 -I - "$DOWNLOAD_DIR/api_record.json" "$CCL_ID" "$CCL_BYTES" "$CCL_SHA256" \
  "$LOADER_ID" "$LOADER_BYTES" "$LOADER_SHA256" <<'PY'
import json, sys
path, ccl_id, ccl_bytes, ccl_sha, ld_id, ld_bytes, ld_sha = sys.argv[1:]
api = json.load(open(path, encoding="utf-8"))
assert api.get("id") == "kbbrw99vh8", api.get("id")
assert api.get("version") == 5, f"dataset version changed: {api.get('version')}"
assert api["doi"]["id"] == "10.17632/kbbrw99vh8.5", api["doi"]
lic = api["data_licence"]
assert lic["short_name"] == "CC BY 4.0" and "creativecommons.org/licenses/by/4.0" in lic["url"], lic
assert "high voltage converter modulators" in api["description"].lower()
files = {f["filename"]: f for f in api["files"]}
for name, fid, size, sha in (("CCL.npy", ccl_id, ccl_bytes, ccl_sha), ("load_dataset.py", ld_id, ld_bytes, ld_sha)):
    f = files.get(name)
    assert f is not None, f"{name} missing from API record"
    cd = f["content_details"]
    assert f["id"] == fid, (name, f["id"])
    assert int(f["size"]) == int(size) == int(cd["size"]), (name, f["size"])
    assert cd["sha256_hash"] == sha, (name, cd["sha256_hash"])
print(f"api record ok: id={api['id']} version={api['version']} doi={api['doi']['id']} "
      f"licence={lic['short_name']} files={len(api['files'])}")
PY

# ------------------------------------------------------------- loader script
LOADER="$DOWNLOAD_DIR/load_dataset.py"
if ! valid_file "$LOADER" "$LOADER_BYTES" "$LOADER_SHA256"; then
  rm -f "$LOADER.part"
  curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --max-time 300 --max-filesize 100000 --user-agent "$UA" \
    --output "$LOADER.part" "$FILE_BASE/$LOADER_ID/file_downloaded"
  valid_file "$LOADER.part" "$LOADER_BYTES" "$LOADER_SHA256" \
    || { echo "FATAL: load_dataset.py size/sha256 mismatch" >&2; exit 1; }
  mv "$LOADER.part" "$LOADER"
fi
# The loader is data only here: never executed, just checked for the labels.
python3 -I - "$LOADER" <<'PY'
import sys
text = open(sys.argv[1], encoding="utf-8").read()
labels = "features=['A+IGBT-I', 'A+*IGBT-I', 'B+IGBT-I', 'B+*IGBT-I', 'C+IGBT-I', 'C+*IGBT-I', 'A-FLUX', \n          'B-FLUX', 'C-FLUX', 'MOD-V', 'MOD-I', 'CB-I', 'CB-V', 'DV/DT']"
assert labels in text, "channel label list changed in load_dataset.py"
assert "400e-9" in text, "sampling interval changed in load_dataset.py"
print("load_dataset.py ok: 14 channel labels and 400 ns sampling confirmed")
PY

# ------------------------------------------------------------------ CCL.npy
CCL="$DOWNLOAD_DIR/CCL.npy"
if valid_file "$CCL" "$CCL_BYTES" "$CCL_SHA256"; then
  echo "cache hit CCL.npy"
else
  rm -f "$CCL"
  if [[ -f "$CCL.part" ]] && (( $(stat -c %s "$CCL.part") > CCL_BYTES )); then
    echo "oversized partial file, restarting"
    rm -f "$CCL.part"
  fi
  for attempt in 1 2 3; do
    if curl --fail --silent --show-error --location -C - \
         --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
         --speed-limit 1024 --speed-time 120 --max-filesize $((CCL_BYTES + 1024)) \
         --user-agent "$UA" --output "$CCL.part" "$FILE_BASE/$CCL_ID/file_downloaded"; then
      break
    fi
    echo "curl failed attempt=$attempt partial_bytes=$(stat -c %s "$CCL.part" 2>/dev/null || echo 0)" >&2
    if [[ "$attempt" == 3 ]]; then echo "FATAL: CCL.npy transfer failed" >&2; exit 1; fi
    sleep $((attempt * 10))
  done
  got="$(stat -c %s "$CCL.part")"
  if [[ "$got" != "$CCL_BYTES" ]]; then
    echo "FATAL: CCL.npy size $got != $CCL_BYTES (partial kept for resume)" >&2
    exit 1
  fi
  sha="$(sha256sum "$CCL.part" | awk '{print $1}')"
  if [[ "$sha" != "$CCL_SHA256" ]]; then
    rm -f "$CCL.part"
    echo "FATAL: CCL.npy sha256 $sha != $CCL_SHA256 (partial removed)" >&2
    exit 1
  fi
  mv "$CCL.part" "$CCL"
fi
echo "CCL.npy ok bytes=$CCL_BYTES sha256=$CCL_SHA256 md5=$(md5sum "$CCL" | awk '{print $1}')"
python3 -I "$RECIPE_DIR/scripts/hvcm_npy.py" check "$CCL"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
