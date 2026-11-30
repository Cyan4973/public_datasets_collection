#!/usr/bin/env bash
# Resolve the pinned source list (sources.tsv) for
# bkg_igs_galileo_broadcast_ephemeris_f64.
#
# For every 2024 day-of-year 001..366 this script reads the BKG IGS GDC
# BRDC day-directory listing, requires at most one
# BRDC00WRD_R_2024DDD0000_01D_EN.rnx.gz entry (the BKG BNC merged Galileo
# navigation file), skips (and reports on stderr) days where BKG
# published none, and records the HTTP HEAD Content-Length, Last-Modified
# and ETag. BKG publishes no checksum files next to the BRDC files, so the
# sha256 column is left empty here; download.sh records observed digests and
# the 6 digests from the authoring probe (doy 001, 082, 100, 150,
# 283, 366) are pinned by hand in sources.tsv.
#
# Metadata only: directory listings and HEAD requests, no data bytes.
# Usage: bash discover.sh [output.tsv]   (default: stdout)
set -euo pipefail

BASE="https://igs.bkg.bund.de/root_ftp/IGS/BRDC/2024"
UA="openzl-public-datasets-igs-brdc-discover/1.0"
OUT="${1:-/dev/stdout}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

printf 'doy\tfilename\tsize_bytes\tlast_modified\tetag\tsha256\turl\n' > "$TMP/sources.tsv"
for doy in $(seq 1 366); do
  ddd="$(printf '%03d' "$doy")"
  listing="$TMP/day_$ddd.html"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --max-time 120 --user-agent "$UA" --output "$listing" "$BASE/$ddd/"
  name="BRDC00WRD_R_2024${ddd}0000_01D_EN.rnx.gz"
  hits="$(grep -c "href=\"$name\"" "$listing" || true)"
  if [ "$hits" = "0" ]; then
    # BKG did not publish the merged WRD Galileo file for this day; record it
    # as an absent day (README lists them) instead of substituting another
    # merge product.
    echo "absent doy=$ddd name=$name" >&2
    continue
  fi
  if [ "$hits" != "1" ]; then
    echo "expected at most one listing entry for $name in day $ddd, found $hits" >&2
    exit 1
  fi
  url="$BASE/$ddd/$name"
  headers="$(curl --fail --silent --show-error --location --head --retry 5 \
    --retry-delay 3 --max-time 60 --user-agent "$UA" "$url" | tr -d '\r')"
  final="$(printf '%s\n' "$headers" | awk 'BEGIN{b=""} /^HTTP\//{b=""} {b=b $0 "\n"} END{printf "%s", b}')"
  size="$(printf '%s' "$final" | awk -F': ' 'tolower($1)=="content-length"{print $2}' | tail -1)"
  modified="$(printf '%s' "$final" | awk -F': ' 'tolower($1)=="last-modified"{print $2}' | tail -1)"
  etag="$(printf '%s' "$final" | awk -F': ' 'tolower($1)=="etag"{print $2}' | tail -1 | tr -d '"')"
  case "$size" in
    ''|*[!0-9]*) echo "no Content-Length for $url" >&2; exit 1 ;;
  esac
  printf '%s\t%s\t%s\t%s\t%s\t\t%s\n' "$ddd" "$name" "$size" "$modified" "$etag" "$url" \
    >> "$TMP/sources.tsv"
done
cat "$TMP/sources.tsv" > "$OUT"
