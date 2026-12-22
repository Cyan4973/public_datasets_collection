#!/usr/bin/env bash
# Download the NEFSC Fall (InPort 22560) and Spring (InPort 22561) bottom-trawl
# survey zips and the SVDBS support tables from the NMFS Open Data Portal GCS
# bucket nmfs_odp_nefsc, each pinned by GCS object generation (?generation=),
# exact byte size and GCS MD5 (base64, as in x-goog-hash). NEFSC refreshes these
# zips in place; fetching by generation means a refreshed upstream object cannot
# silently change the samples (a deleted old generation fails loudly instead).
#
# Validation: size + MD5 must match the pins; survey zips must hold exactly the
# five documented members, pass a full CRC test, carry the expected SVLEN header,
# an SVSTA header with CRUISE6/SVVESSEL, and the pinned in-scope cruise list
# (PURPOSE_CODE 10, season FALL: 62 cruises 196307..202504; SPRING: 59 cruises
# 196803..202602). Transfers resume (curl -C -) and are bounded by a stall
# timeout, never by a total --max-time.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_nefsc_bottom_trawl_svlen_fish_length_cm_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://storage.googleapis.com/nmfs_odp_nefsc/PARR/PEMAD/ESB"
TOOL=(python3 -I "$RECIPE_DIR/scripts/nefsc_svlen.py")
MAX_TRIES="${MAX_TRIES:-8}"

# local name | bucket path | generation | bytes | md5 (base64) | check mode
RESOURCES=(
  "22560_NEFSCFallFisheriesIndependentBottomTrawlData.zip|22560/22560_NEFSCFallFisheriesIndependentBottomTrawlData.zip|1773259069591344|24733173|jk215g2WGeJnOfegLQf35w==|FALL"
  "22561_NEFSCSpringFisheriesIndependentBottomTrawlData.zip|22561/22561_NEFSCSpringFisheriesIndependentBottomTrawlData.zip|1782398640410418|21997123|kN4zrB3GWw3PU0tUMXZE3A==|SPRING"
  "SVDBS_SupportTables.zip|SVDBS/SVDBS_SupportTables.zip|1678463161517223|28344|AbcEfWoXKHctxz1n3epmHA==|SUPPORT"
)

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

md5b64() {
  python3 -I -c 'import base64,hashlib,sys
h=hashlib.md5()
with open(sys.argv[1],"rb") as f:
    for c in iter(lambda: f.read(1<<20), b""): h.update(c)
print(base64.b64encode(h.digest()).decode())' "$1"
}
fsize() { wc -c < "$1" | tr -d ' '; }

INV="$DOWNLOAD_DIR/inventory.tsv"
printf 'file\tgeneration\tbytes\tmd5_b64\tsha256\tcheck\n' > "$INV.new"

for spec in "${RESOURCES[@]}"; do
  IFS='|' read -r name path gen size md5 mode <<<"$spec"
  out="$DOWNLOAD_DIR/$name"
  part="$out.part"
  url="$BASE/$path?generation=$gen"
  if [ -f "$out" ] && [ "$(fsize "$out")" = "$size" ] && [ "$(md5b64 "$out")" = "$md5" ]; then
    echo "cached $name ($size bytes, md5 ok)"
  else
    rm -f "$out"
    [ -f "$part" ] && [ "$(fsize "$part")" -gt "$size" ] && rm -f "$part"
    ok=0
    for try in $(seq 1 "$MAX_TRIES"); do
      have=0; [ -f "$part" ] && have="$(fsize "$part")"
      if [ "$have" = "$size" ]; then ok=1; break; fi
      echo "fetch $name try=$try resume_from=$have url=$url"
      if curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
          --user-agent "openzl-public-datasets/1.0" -o "$part" "$url"; then
        [ "$(fsize "$part")" = "$size" ] && { ok=1; break; }
      fi
      sleep $((try * 5))
    done
    [ "$ok" = 1 ] || { echo "FATAL: $name not fetched after $MAX_TRIES tries" >&2; exit 1; }
    got_md5="$(md5b64 "$part")"
    if [ "$got_md5" != "$md5" ]; then
      rm -f "$part"
      echo "FATAL: $name md5 $got_md5 != pinned $md5 (removed; re-run to refetch)" >&2
      exit 1
    fi
    mv "$part" "$out"
    echo "fetched $name ($size bytes, md5 ok)"
  fi
  if ! line="$("${TOOL[@]}" check-zip --zip "$out" --season "$mode")"; then
    echo "FATAL: $name failed semantic validation" >&2
    exit 1
  fi
  echo "valid $line"
  sha="$(sha256sum "$out" | cut -d' ' -f1)"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$name" "$gen" "$size" "$md5" "$sha" "$line" >> "$INV.new"
done

mv "$INV.new" "$INV"
cp "$INV" "$LOG_DIR/inventory.$RUN_TS.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID total_bytes=$(cat "$DOWNLOAD_DIR"/*.zip | wc -c)"
