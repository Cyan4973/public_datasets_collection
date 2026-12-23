#!/usr/bin/env bash
# Download only the pinned ODIM_H5 volume members (volumes.tsv) out of the
# AURA daily AU63 zips on NCI THREDDS, through explicit HTTP byte ranges:
# for each member, the range [local header offset, end of deflate stream].
# The whole daily zips (0.7-1.4 GB each) are never fetched.
#
# Per member: HEAD the zip and require the pinned content-length and
# Last-Modified (offsets are only valid for that exact archive), fetch the
# range (the server rejects open/suffix ranges, so start-end is explicit),
# then validate it: exact size, local header vs pinned central-directory
# CRC32/sizes/name, raw inflate to the pinned size, CRC32, HDF5 signature and
# a structural decode of the VRADDH moment of every sweep.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nci_aura_darwin_berrimah_vraddh_dealiased_velocity_u16"
BASE_URL="https://thredds.nci.org.au/thredds/fileServer"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
VOLUMES="$RECIPE_DIR/volumes.tsv"
UA="openzl-public-datasets-aura-vraddh/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

EXPECTED="$(grep -vc '^#' "$VOLUMES")"

# Liveness: one-byte explicit range GET on the first pinned zip.
first_path="$(grep -v '^#' "$VOLUMES" | head -n 1 | cut -f3)"
curl -fsSL --max-time 60 -r 0-0 -o /dev/null --user-agent "$UA" "$BASE_URL/$first_path" \
  || { echo "FATAL: NCI THREDDS not reachable ($BASE_URL/$first_path)" >&2; exit 1; }

# Remove member files of earlier pins that are no longer in volumes.tsv, so
# the download directory holds exactly the declared resources.
for f in "$DOWNLOAD_DIR"/*.zipentry "$DOWNLOAD_DIR"/*.zipentry.part; do
  [ -e "$f" ] || continue
  m="$(basename "$f")"; m="${m%.part}"; m="${m%.zipentry}"
  if ! grep -v '^#' "$VOLUMES" | cut -f2 | grep -qxF "$m"; then
    echo "remove stale (unpinned) $f"
    rm -f "$f"
  fi
done

validate() {
  python3 -I "$RECIPE_DIR/scripts/validate_download.py" "$VOLUMES" "$1" "$2"
}

count=0
total=0
while IFS=$'\t' read -r date member zip_path zip_size zip_lastmod entry_off data_rel csize _usize _crc _kb _area; do
  case "$date" in ''|'#'*) continue ;; esac
  dest="$DOWNLOAD_DIR/$member.zipentry"
  esize=$((data_rel + csize))
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" -eq "$esize" ] && validate "$member" "$dest"; then
    :
  else
    rm -f "$dest" "$dest.part"
    url="$BASE_URL/$zip_path"
    head="$(curl -fsSI --max-time 120 --retry 5 --retry-delay 5 --retry-all-errors --user-agent "$UA" "$url" | tr -d '\r')"
    got_size="$(printf '%s\n' "$head" | awk -F': ' 'tolower($1)=="content-length"{print $2}' | tail -n 1)"
    got_lm="$(printf '%s\n' "$head" | awk -F': ' 'tolower($1)=="last-modified"{print $2}' | tail -n 1)"
    if [ "$got_size" != "$zip_size" ] || [ "$got_lm" != "$zip_lastmod" ]; then
      echo "FATAL: $zip_path changed upstream (size $got_size vs $zip_size, Last-Modified '$got_lm' vs '$zip_lastmod'); re-run discover.sh" >&2
      exit 1
    fi
    end=$((entry_off + esize - 1))
    echo "fetch $member bytes $entry_off-$end ($esize) of $zip_path"
    ok=0
    for attempt in 1 2 3 4 5; do
      if curl -fsS -r "$entry_off-$end" --retry 10 --retry-delay 5 --retry-all-errors \
           --speed-limit 1024 --speed-time 120 --user-agent "$UA" -o "$dest.part" "$url" \
         && [ "$(stat -c %s "$dest.part")" -eq "$esize" ]; then
        ok=1
        break
      fi
      echo "retry $attempt for $member (got $(stat -c %s "$dest.part" 2>/dev/null || echo 0) bytes)"
      rm -f "$dest.part"
      sleep 10
    done
    if [ "$ok" -ne 1 ]; then
      echo "FATAL: could not fetch the byte range of $member" >&2
      exit 1
    fi
    if ! validate "$member" "$dest.part"; then
      rm -f "$dest.part"
      echo "FATAL: validation failed for $member" >&2
      exit 1
    fi
    mv "$dest.part" "$dest"
  fi
  count=$((count + 1))
  total=$((total + esize))
done < "$VOLUMES"

if [ "$count" -ne "$EXPECTED" ]; then
  echo "FATAL: expected $EXPECTED pinned members, got $count" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID members=$count bytes=$total"
