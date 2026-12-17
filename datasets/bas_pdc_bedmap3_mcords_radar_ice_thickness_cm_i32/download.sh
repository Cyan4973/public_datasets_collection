#!/usr/bin/env bash
# Fetch the 10 pinned Bedmap3 standardised-point CSVs from the CReSIS MCoRDS
# radar family (UK Polar Data Centre RAMADDA) plus the DataCite record that
# carries the CC BY 4.0 rights statement.
#
# The RAMADDA server ignores HTTP Range (a ranged GET returns 200 with the
# full body), so `curl -C -` cannot resume: each file is fetched whole into a
# .part file with stall-based limits (no --max-time), retried from scratch on
# failure, size-checked against the pinned Content-Length, then renamed.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bas_pdc_bedmap3_mcords_radar_ice_thickness_cm_i32"
DOI_UUID="91523ff9-d621-46b3-87f7-ffb6efcd1847"
BASE="https://ramadda.data.bas.ac.uk/repository/entry/get"
DATACITE_URL="https://api.datacite.org/dois/10.5285/$DOI_UUID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-bedmap3/1.0"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# --- rights record (small) ---------------------------------------------------
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 2000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/datacite.json.part" "$DATACITE_URL"
mv "$DOWNLOAD_DIR/datacite.json.part" "$DOWNLOAD_DIR/datacite.json"
python3 -I - "$DOWNLOAD_DIR/datacite.json" <<'PY'
import json, sys
attrs = json.load(open(sys.argv[1], encoding="utf-8"))["data"]["attributes"]
rights = attrs.get("rightsList") or []
if not any(r.get("rightsIdentifier", "").lower() == "cc-by-4.0" for r in rights):
    raise SystemExit(f"DataCite rightsList lacks CC-BY-4.0: {rights}")
title = attrs["titles"][0]["title"]
if "BEDMAP3" not in title or "standardised data points" not in title:
    raise SystemExit(f"unexpected DataCite title {title!r}")
print(f"datacite_ok title={title!r} rights=cc-by-4.0 version={attrs.get('version')}")
PY

# --- pinned CSVs ---------------------------------------------------------------
fetch_whole() {
  local name="$1" expected="$2" out="$DOWNLOAD_DIR/$1"
  local id url attempt actual
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$expected" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit file=$name bytes=$expected"
    return 0
  fi
  id="$(printf '/%s' "$name" | base64 -w0)"
  url="$BASE/$name?entryid=synth:$DOI_UUID:$id"
  for attempt in 1 2 3 4 5; do
    rm -f "$out.part"
    echo "fetch file=$name attempt=$attempt expected_bytes=$expected"
    if curl --fail --location --silent --show-error \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$out.part" "$url"; then
      actual="$(stat -c %s "$out.part")"
      if [ "$actual" = "$expected" ]; then
        mv "$out.part" "$out"
        return 0
      fi
      echo "size mismatch file=$name expected=$expected actual=$actual"
    fi
    sleep $((attempt * 10))
  done
  echo "FATAL: could not fetch $name with the pinned size" >&2
  exit 1
}

while IFS=$'\t' read -r name size sha instrument; do
  case "$name" in ''|'#'*) continue ;; esac
  fetch_whole "$name" "$size"
done < "$RECIPE_DIR/sources.tsv"

# --- semantic validation -------------------------------------------------------
python3 -I - "$RECIPE_DIR/sources.tsv" "$DOWNLOAD_DIR" <<'PY'
import hashlib, sys
from pathlib import Path
EXPECTED_HEADER = ("trajectory_id,trace_number,longitude (degree_east),latitude (degree_north),date,"
                   "time_UTC,surface_altitude (m),land_ice_thickness (m),bedrock_altitude (m),"
                   "two_way_travel_time (m),aircraft_altitude (m),along_track_distance (m)")
LICENSE = "#license: https://creativecommons.org/licenses/by/4.0/"
META = "#metadata_link: https://doi.org/10.5285/91523ff9-d621-46b3-87f7-ffb6efcd1847"
ddir = Path(sys.argv[2])
sums = []
for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    if not line or line.startswith("#"):
        continue
    name, size, sha, instrument = line.split("\t")
    path = ddir / name
    if path.stat().st_size != int(size):
        raise SystemExit(f"{name}: size mismatch")
    comments, header = [], None
    with path.open("r", encoding="utf-8", newline="") as fh:
        for _ in range(64):
            ln = fh.readline().rstrip("\r\n")
            if ln.startswith("#"):
                comments.append(ln)
            else:
                header = ln
                break
    if header != EXPECTED_HEADER:
        raise SystemExit(f"{name}: unexpected column header {header!r}")
    if LICENSE not in comments or META not in comments:
        raise SystemExit(f"{name}: CC BY 4.0 license / Bedmap3 metadata_link lines missing")
    if f"#instrument: {instrument}" not in comments:
        raise SystemExit(f"{name}: instrument line differs from pinned {instrument!r}")
    with path.open("rb") as fh:
        fh.seek(-1, 2)
        if fh.read(1) != b"\n":
            raise SystemExit(f"{name}: does not end with a newline (truncated?)")
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    digest = h.hexdigest()
    if sha != "-" and digest != sha:
        raise SystemExit(f"{name}: sha256 {digest} != pinned {sha}")
    sums.append(f"{digest}  {name}")
    print(f"validated file={name} bytes={size} sha256={digest} instrument={instrument!r}")
(ddir / "SHA256SUMS.observed").write_text("\n".join(sums) + "\n", encoding="utf-8")
PY
echo "[$(date -Is)] download done dataset=$DATASET_ID"
