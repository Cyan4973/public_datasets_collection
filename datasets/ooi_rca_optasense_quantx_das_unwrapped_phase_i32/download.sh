#!/usr/bin/env bash
# Download five pinned 60-s OptaSense QuantX HDF5 files of the OOI RCA 2021
# community DAS experiment (North cable, transmit fiber, configuration
# North-C1-LR-P1kHz-GL50m-Sp2m-FS200Hz, run started 2021-11-03T15:06:51-0700),
# plus the small provenance / license-evidence resources.
#
# The piweb server is Python SimpleHTTP and IGNORES HTTP Range requests, so
# `curl -C -` would append a second full copy.  Each HDF5 file is therefore
# fetched whole into a .part file (stall-based abort, no --max-time), checked
# against its pinned Content-Length and the HDF5 signature, and on any failure
# the .part file is deleted and the whole file re-fetched (max 5 attempts).
# A complete file already present with the pinned size (and sha256, when
# pinned) is reused.
#
# Resources (anonymous HTTP/HTTPS, no credentials):
#   * 5 x ~0.82 GB HDF5 files, total 4,113,866,799 bytes
#   * run directory listing (~339 KB): used to check the pinned picks sit at
#     listing indices 239/719/1199/1679/2159 of 2,399 (even 8-h spread)
#   * processed/metadata/readme.pdf (1,871,352 B, sha256 pinned)
#   * Geometry/.../north_DAS_latlondepth.txt (2,048,670 B, sha256 pinned):
#     defines the locus window 942..32459 (beach landing .. repeater)
#   * OOI Data Use Policy 1102-00010 PDF (155,027 B, sha256 pinned)
#   * OOI news release 2022-02 (HTML, content-checked): Navy release for
#     public use and the piweb access link
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ooi_rca_optasense_quantx_das_unwrapped_phase_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
PIWEB="http://piweb.ooirsn.uw.edu/das"
RUN_URL="$PIWEB/data/Optasense/NorthCable/TransmitFiber/North-C1-LR-P1kHz-GL50m-Sp2m-FS200Hz_2021-11-03T15_06_51-0700/"

# name | size (HEAD Content-Length, 2026-12-23) | sha256 (pinned from the first download, 2026-12-23)
FILES=(
  "North-C1-LR-P1kHz-GL50m-Sp2m-FS200Hz_2021-11-04T020702Z.h5|817119474|127a2148073c510e5230bec6049bc39905ac002ec2f3068cb44dc97aca764983"
  "North-C1-LR-P1kHz-GL50m-Sp2m-FS200Hz_2021-11-04T100702Z.h5|810871132|71115f16130ce8aa6b1af9251fbd61aff22b13204225cd777e1c632431a3fb65"
  "North-C1-LR-P1kHz-GL50m-Sp2m-FS200Hz_2021-11-04T180702Z.h5|832490323|2e2b59fe74f6befd576f4d04abc3989cc8f00faec885e112d3d28bbbbf6ef983"
  "North-C1-LR-P1kHz-GL50m-Sp2m-FS200Hz_2021-11-05T020702Z.h5|829969333|975ba8fa5df0b97aed59af2467c076e1548909dc73792cc25b7dd3a0ded88fb6"
  "North-C1-LR-P1kHz-GL50m-Sp2m-FS200Hz_2021-11-05T100702Z.h5|823416537|ac43b649904524144f6e0f89012e76e4b901570ee921bb6932914e12fd6df499"
)

# local name | URL | size | sha256
SMALL=(
  "readme.pdf|$PIWEB/processed/metadata/readme.pdf|1871352|d7da6647d0c4ff94cc122d193314ef0cc57ed52d6fe704957c9a153110946f89"
  "north_DAS_latlondepth.txt|$PIWEB/processed/metadata/Geometry/OOI_RCA_DAS_channel_location_with_depth/north_DAS_latlondepth.txt|2048670|164b776573260dbf27b094ccb5404ea2f4c785c57adc66b459f555c8159b4b88"
  "1102-00010_Data_Use_Policy_OOI.pdf|https://oceanobservatories.org/wp-content/uploads/2024/01/1102-00010_Data_Use_Policy_OOI.pdf|155027|52dc5db1709f3a264eec678fa8e71a107d3209b83f5ee7999ea1bf11d8b990d2"
)
NEWS_URL="https://oceanobservatories.org/2022/02/distributed-acoustic-sensing-lays-groundwork-for-earthquake-tsunami-warnings-and-more/"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1

small_get() {  # url output
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --connect-timeout 30 \
    --max-time 600 --user-agent "$UA" --output "$2" "$1"
}

# ------------------------------------------------------------ small resources
for entry in "${SMALL[@]}"; do
  IFS='|' read -r name url size sha <<< "$entry"
  target="$DOWNLOAD_DIR/$name"
  if [[ -f "$target" && "$(sha256sum "$target" | awk '{print $1}')" == "$sha" ]]; then
    echo "reuse $name"
    continue
  fi
  small_get "$url" "$target.part"
  got_size="$(stat -c %s "$target.part")"
  got_sha="$(sha256sum "$target.part" | awk '{print $1}')"
  if [[ "$got_size" != "$size" || "$got_sha" != "$sha" ]]; then
    echo "FATAL: $name changed upstream: size $got_size (want $size), sha256 $got_sha (want $sha)" >&2
    rm -f "$target.part"; exit 1
  fi
  mv "$target.part" "$target"
  echo "ok $name size=$size sha256=$sha"
done

news="$DOWNLOAD_DIR/ooi_news_2022-02_das.html"
small_get "$NEWS_URL" "$news.part"
grep -qF 'released the data for public use' "$news.part" || {
  echo "FATAL: OOI news release no longer states the public release" >&2; exit 1; }
grep -qF 'piweb.ooirsn.uw.edu/das' "$news.part" || {
  echo "FATAL: OOI news release no longer links piweb.ooirsn.uw.edu/das" >&2; exit 1; }
mv "$news.part" "$news"
echo "ok news release: 'released the data for public use', access link piweb.ooirsn.uw.edu/das"

small_get "$RUN_URL" "$DOWNLOAD_DIR/run_listing.html"
python3 "$RECIPE_DIR/scripts/validate_download.py" --download-dir "$DOWNLOAD_DIR" --listing-only

# ----------------------------------------------------------------- HDF5 files
: > "$DOWNLOAD_DIR/checksums.sha256.part"
for entry in "${FILES[@]}"; do
  IFS='|' read -r name size sha <<< "$entry"
  target="$DOWNLOAD_DIR/$name"
  url="$RUN_URL$name"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    echo "reuse $name ($size bytes)"
  else
    rm -f "$target"
    ok=0
    for attempt in 1 2 3 4 5; do
      rm -f "$target.part"   # server ignores Range: never resume, always re-fetch whole
      echo "[$(date -Is)] fetch attempt=$attempt $url ($size bytes)"
      if curl --fail --location --silent --show-error --connect-timeout 30 \
           --speed-limit 1024 --speed-time 120 --max-filesize 900000000 \
           --user-agent "$UA" --output "$target.part" "$url"; then
        got="$(stat -c %s "$target.part")"
        if [[ "$got" == "$size" ]]; then
          ok=1
          break
        fi
        echo "size mismatch: got $got, expected $size" >&2
      else
        echo "curl failed attempt=$attempt" >&2
      fi
      rm -f "$target.part"
      sleep $((attempt * 15))
    done
    [[ "$ok" == 1 ]] || { echo "FATAL: could not fetch $url" >&2; exit 1; }
    head -c 8 "$target.part" | cmp -s - <(printf '\x89HDF\r\n\032\n') || {
      echo "FATAL: $name does not start with the HDF5 signature" >&2; rm -f "$target.part"; exit 1; }
    mv "$target.part" "$target"
  fi
  got_sha="$(sha256sum "$target" | awk '{print $1}')"
  if [[ -n "$sha" && "$got_sha" != "$sha" ]]; then
    echo "FATAL: sha256 mismatch for $name: $got_sha != $sha" >&2
    rm -f "$target"
    exit 1
  fi
  printf '%s  %s\n' "$got_sha" "$name" >> "$DOWNLOAD_DIR/checksums.sha256.part"
  echo "ok $name size=$size sha256=$got_sha"
done
mv "$DOWNLOAD_DIR/checksums.sha256.part" "$DOWNLOAD_DIR/checksums.sha256"

# ------------------------------------------------------- semantic validation
python3 "$RECIPE_DIR/scripts/validate_download.py" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
