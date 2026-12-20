#!/usr/bin/env bash
# Documents how scripts/pinned_files.tsv was produced (2026-12-20). Metadata
# only: fetches the series Atom feed and sends one HEAD (-L) per listed day
# log. Prints the pin table to stdout; not called by download.sh or build.sh.
# The day list comes from the feed, not from a calendar: unpublished days
# (e.g. 2025-03-15) return 404 and are not listed.
set -euo pipefail
FEED="https://gdi.bsh.de/de/feed/AIS-data-for-ship-emission-measurement-on-the-mesurementsite-Wedel-2025-series.xml"
printf 'day\tsize_bytes\tlast_modified\tstatic_path\n'
curl -fsSL --max-time 120 "$FEED" \
  | grep -o 'href="https://gdi.bsh.de/de/data/[^"]*Wedel-2025-[0-9][0-9]_[0-9][0-9]\.log"' \
  | sed 's/^href="//; s/"$//' | sort -u \
  | while read -r url; do
      h="$(curl -sIL --retry 3 --max-time 60 "$url" | tr -d '\r')"
      code="$(awk '/^HTTP/{c=$2} END{print c}' <<<"$h")"
      [[ "$code" == "200" ]] || { echo "HEAD $url -> $code" >&2; exit 1; }
      len="$(awk -F': ' 'tolower($1)=="content-length"{l=$2} END{print l}' <<<"$h")"
      lm="$(awk -F': ' 'tolower($1)=="last-modified"{l=$2} END{print l}' <<<"$h")"
      loc="$(awk -F': ' 'tolower($1)=="location"{l=$2} END{print l}' <<<"$h")"
      day="$(sed -E 's/.*Wedel-(2025)-([0-9]{2})_([0-9]{2})\.log$/\1-\2-\3/' <<<"$url")"
      printf '%s\t%s\t%s\t%s\n' "$day" "$len" "$lm" "${loc#https://gdi.bsh.de/}"
    done
