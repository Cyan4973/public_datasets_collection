#!/usr/bin/env bash
# Documents how sources.tsv was resolved (metadata probes only; not part of
# the download/build path). Steps:
#   1. R2R fileset API listing for device_type=ctd; raw SBE 911plus filesets
#      (format 100073, bagged, payload 40-800 MB), excluding every fileset of
#      the accepted fluorometer recipe
#   2. resolve every candidate's download_url (HTTP 303 to the R2R Globus
#      HTTPS tarball, or to an NCEI accession page -> skipped)
#   3. 64 KB range GET of every Globus bag: bag-info.txt license gate
#   4. HEAD Content-Length of the permissive bags
#   5. stream the prefix of each permissive bag in the 8-150 MB window up to
#      its first .XMLCON and first .hex (only when both end within 30 MB of
#      uncompressed tar stream)
#   6. screen: unsuppressed-frequency, non-averaged SBE 911plus with an
#      SBE 3plus-band primary TemperatureSensor; first cast within the
#      physical window
#   7. >= 5 non-test casts, per-vessel spread -> sources.tsv
#
#   DATA_DIR=/tmp/somewhere bash discover.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="r2r_sbe911plus_ctd_sbe3_temperature_frequency_x256_u32"
EXCLUDE="$REPO_ROOT/datasets/r2r_sbe911plus_ctd_eco_fluorometer_ad_codes_u16/sources.tsv"
DISC="$DATA_ROOT/discovery/$DATASET_ID"
UA="openzl-public-datasets-r2r-ctd-discover/1.0"
PY="python3 -I $RECIPE_DIR/scripts/discover.py"
mkdir -p "$DISC/heads" "$DISC/probe"

curl -sS -f --max-time 600 -A "$UA" 'https://service.rvdata.us/api/fileset/?device_type=ctd' \
  -o "$DISC/ctd_filesets.json"
$PY list --disc-dir "$DISC" --exclude "$EXCLUDE" > "$DISC/candidates.tsv"

# 2. redirect targets (no body).
cut -f4 "$DISC/candidates.tsv" | xargs -P 12 -I{} sh -c \
  'printf "%s\t%s\n" "{}" "$(curl -sS -o /dev/null --max-time 30 -A "'"$UA"'" -w "%{http_code}\t%{redirect_url}" "{}")"' \
  > "$DISC/redirects.tsv"
$PY globus --disc-dir "$DISC" > "$DISC/globus.txt"

# 3. bag-info.txt / file-info.txt / manifests are the first tar members.
xargs -P 12 -I{} sh -c 'f="'"$DISC"'/heads/$(basename "{}" .tar.gz).gz"; [ -s "$f" ] || curl -sS -f --max-time 60 -A "'"$UA"'" -r 0-65535 -o "$f" "{}" || true' \
  < "$DISC/globus.txt"
$PY permissive --disc-dir "$DISC"

# 4. bag sizes.
cut -f6 "$DISC/perm.tsv" | xargs -P 12 -I{} sh -c \
  'printf "%s\t%s\n" "$(basename {} .tar.gz)" "$(curl -sS -I --max-time 60 -A "'"$UA"'" {} | tr -d "\r" | awk "tolower(\$1)==\"content-length:\"{v=\$2} END{print v}")"' \
  > "$DISC/bag_sizes.tsv"

# 5. first .XMLCON and first .hex of each permissive bag in the size window.
awk -F'\t' 'NR==FNR{sz[$1]=$2;next} {m=($9>$10?$9:$10); if($9!="None" && $10!="None" && m<=30000000 && sz[$1]>=8000000 && sz[$1]<=150000000) print $1"\t"$6}' \
  "$DISC/bag_sizes.tsv" "$DISC/perm.tsv" > "$DISC/grab_list.tsv"
export PY DISC UA
xargs -P 8 -L 1 sh -c '[ -s "$DISC/probe/$0.hex" ] || curl -sS --max-time 600 -A "$UA" "$1" 2>/dev/null | $PY grab --disc-dir "$DISC" --base "$0" 2>/dev/null || true' \
  < "$DISC/grab_list.tsv"

# 6-7. screen and select.
$PY check --disc-dir "$DISC"
$PY select --disc-dir "$DISC" --sources-out "$DISC/sources.tsv"
echo "wrote $DISC/sources.tsv (compare with the recipe copy)"
