#!/usr/bin/env bash
# Documents how sources.tsv was resolved (metadata probes only; not part of
# the download/build path). Steps:
#   1. R2R fileset API listing for device_type=ctd
#   2. resolve every raw SBE 911plus fileset's download_url (HTTP 303 to the
#      R2R Globus HTTPS tarball, or to an NCEI accession page -> skipped)
#   3. 64 KB range GET of every Globus bag: bag-info.txt license gate
#   4. stream the prefix of each permissive bag up to its first .XMLCON
#      (only when that member ends within the first 5 MB of the tar stream)
#   5. HEAD Content-Length of bags whose first .XMLCON is an unsuppressed
#      SBE 911plus configuration with a WET Labs ECO-AFL/FL voltage sensor
#   6. size window + per-vessel spread -> sources.tsv
#
#   DATA_DIR=/tmp/somewhere bash discover.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="r2r_sbe911plus_ctd_eco_fluorometer_ad_codes_u16"
DISC="$DATA_ROOT/discovery/$DATASET_ID"
UA="openzl-public-datasets-r2r-ctd-discover/1.0"
PY="python3 -I $RECIPE_DIR/scripts/discover.py"
mkdir -p "$DISC/heads" "$DISC/xml"

curl -sS -f --max-time 600 -A "$UA" 'https://service.rvdata.us/api/fileset/?device_type=ctd' \
  -o "$DISC/ctd_filesets.json"
$PY list --disc-dir "$DISC" > "$DISC/candidates.tsv"

# 2. redirect targets (no body); a few hundred filesets answer 502 persistently.
cut -f4 "$DISC/candidates.tsv" | xargs -P 8 -I{} sh -c \
  'printf "%s\t%s\n" "{}" "$(curl -sS -o /dev/null --max-time 30 -A "'"$UA"'" -w "%{http_code}\t%{redirect_url}" "{}")"' \
  > "$DISC/redirects.tsv"
$PY globus --disc-dir "$DISC" > "$DISC/globus.txt"

# 3. bag-info.txt / file-info.txt / manifests are the first tar members.
xargs -P 8 -I{} sh -c 'f="'"$DISC"'/heads/$(basename "{}" .tar.gz).gz"; [ -s "$f" ] || curl -sS -f --max-time 60 -A "'"$UA"'" -r 0-65535 -o "$f" "{}" || true' \
  < "$DISC/globus.txt"
$PY permissive --disc-dir "$DISC"

# 4. first .XMLCON (and first .hex header) of each permissive bag.
while IFS=$'\t' read -r base _c _f _v _u gurl _rest; do
  [[ -s "$DISC/xml/$base.xmlcon" ]] && continue
  curl -sS --max-time 300 -A "$UA" "$gurl" 2>/dev/null | $PY grab --disc-dir "$DISC" --base "$base" || true
done < "$DISC/perm.tsv"
$PY eco --disc-dir "$DISC" > "$DISC/eco.txt"

# 5. bag sizes.
: > "$DISC/bag_sizes.tsv"
while read -r base; do
  gurl="$(awk -F'\t' -v b="$base" '$1==b{print $6}' "$DISC/perm.tsv")"
  len="$(curl -sS -I --max-time 60 -A "$UA" "$gurl" | tr -d '\r' | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  printf '%s\t%s\n' "$base" "$len" >> "$DISC/bag_sizes.tsv"
done < "$DISC/eco.txt"

# 6. selection.
$PY select --disc-dir "$DISC" --sources-out "$DISC/sources.tsv"
echo "wrote $DISC/sources.tsv (compare with the recipe copy)"
