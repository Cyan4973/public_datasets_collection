#!/usr/bin/env bash
# fetch_one.sh HEALPIX GROUP DOWNLOAD_DIR
# Fetch one whole redrock-main-dark-<hp>.fits (0.05-3 MB) and the per-healpix
# redux_iron_healpix_main_dark_<grp>_<hp>.sha256sum into DOWNLOAD_DIR/<grp>/.
# Files already present are kept (download.sh re-validates every file after
# the fetch loop and deletes invalid ones, so a re-run refetches them).
# Transfers resume with -C - and are bounded by stall detection, not wall time.
set -euo pipefail
hp="$1"
grp="$2"
dir="$3/$grp"
BASE="https://data.desi.lbl.gov/public/dr1/spectro/redux/iron/healpix/main/dark"
UA="openzl-public-datasets-desi-dr1-redrock/1.0"
case "$hp$grp" in *[!0-9]*) echo "FATAL: bad pin $hp $grp" >&2; exit 1 ;; esac
[ $((hp / 100)) = "$grp" ] || { echo "FATAL: healpix $hp not in group $grp" >&2; exit 1; }
mkdir -p "$dir"

get() {
  local url="$1" out="$2" maxbytes="$3" attempt
  [ -s "$out" ] && return 0
  for attempt in 1 2 3 4 5 6; do
    if curl -fsS -L -C - --retry 5 --retry-delay 5 --connect-timeout 60 \
        --speed-limit 1024 --speed-time 120 --max-filesize "$maxbytes" \
        --user-agent "$UA" -o "$out.part" "$url"; then
      mv "$out.part" "$out"
      return 0
    fi
    # A corrupt or over-long partial cannot be resumed: start this file over.
    rm -f "$out.part"
    echo "warn: attempt=$attempt failed url=$url" >&2
    sleep $((attempt * 5))
  done
  echo "FATAL: could not fetch $url" >&2
  return 1
}

get "$BASE/$grp/$hp/redux_iron_healpix_main_dark_${grp}_${hp}.sha256sum" \
  "$dir/redux_iron_healpix_main_dark_${grp}_${hp}.sha256sum" 100000
get "$BASE/$grp/$hp/redrock-main-dark-${hp}.fits" "$dir/redrock-main-dark-${hp}.fits" 50000000
sleep 0.2
