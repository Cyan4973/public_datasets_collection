#!/usr/bin/env bash
# Regenerate stations.tsv: the pinned GeoNet cGNSS station set for
# displacement/1d/east and the HTTP Content-Length of each station's Tilde CSV
# over the fixed window 2000-01-01..2026-12-01.
#
# Metadata only: one GET of /v4/dataSummary/gnss (~175 KB JSON) and one HEAD
# per selected station (no bodies). Stations are selected when the summary's
# east recordCount >= 1000; build.sh applies the final >= 1000 realized-values
# rule inside the cutoff window.
#
# sha256 and row columns are left empty here; they are filled from the first
# complete download (downloads/<id>/vintage.tsv) so later runs fail loudly if
# GeoNet reprocesses the solutions.
#
# Usage: bash discover.sh [OUT_TSV]   (default: stations.tsv next to this script)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-$RECIPE_DIR/stations.tsv}"
TMP="$(mktemp -d /tmp/geonet_tilde_gnss_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT
UA="openzl-public-datasets-geonet-tilde-gnss/1.0"
API="https://tilde.geonet.org.nz/v4"
START="2000-01-01"
END="2026-12-01"

curl --fail --silent --show-error --location --max-time 120 --retry 5 --retry-delay 5 \
  --user-agent "$UA" --output "$TMP/summary.json" "$API/dataSummary/gnss"
python3 -I "$RECIPE_DIR/scripts/geonet_gnss.py" select --summary "$TMP/summary.json" --out "$TMP/sel.tsv"

printf 'station\tsummary_east_records\tsummary_earliest\tsummary_latest\tcontent_length\tsha256\trows\turl\n' > "$TMP/out.tsv"
while IFS=$'\t' read -r st rc first last; do
  url="$API/data/gnss/$st/displacement/-/1d/east/$START/$END"
  # A HEAD that misses the CDN cache is answered without Content-Length; the
  # origin response is then cached, so repeat the HEAD a few times.
  clen=""; ctype=""
  for try in 1 2 3 4 5 6; do
    hdr="$(curl --fail --silent --show-error --location --head --max-time 120 --retry 5 --retry-delay 5 \
      --user-agent "$UA" -H 'Accept: text/csv' "$url")"
    ctype="$(printf '%s' "$hdr" | tr -d '\r' | awk 'tolower($1)=="content-type:"{print $2}' | tail -1)"
    clen="$(printf '%s' "$hdr" | tr -d '\r' | awk 'tolower($1)=="content-length:"{print $2}' | tail -1)"
    [[ "$clen" =~ ^[0-9]+$ ]] && break
    sleep $((try * 3))
  done
  if [ "$ctype" != "text/csv" ] || ! [[ "$clen" =~ ^[0-9]+$ ]]; then
    echo "FATAL: $st HEAD gave content-type=$ctype content-length=$clen" >&2
    exit 1
  fi
  printf '%s\t%s\t%s\t%s\t%s\t\t\t%s\n' "$st" "$rc" "$first" "$last" "$clen" "$url" >> "$TMP/out.tsv"
  echo "$st records=$rc content_length=$clen"
  sleep 0.5
done < "$TMP/sel.tsv"
mv "$TMP/out.tsv" "$OUT"
echo "wrote $OUT stations=$(($(wc -l < "$OUT") - 1))"
