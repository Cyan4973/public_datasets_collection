#!/usr/bin/env bash
# Resolve the pinned source list (sources.tsv) for
# epn_euref_weekly_combined_tropo_zenith_total_delay_decimm_u16.
#
# Lists every GPS-week directory /root_ftp/EUREF/products/<WWWW>/ on the BKG
# EPN data centre from WEEK_MIN (default 2025, before the first long-name
# weekly TRO 2.00 file) to the highest week directory, keeps only the exact
# long-name weekly combined troposphere file
#   EUR0OPSFIN_<YYYYDDD>0000_07D_01H_TRO.TRO.gz
# whose <YYYYDDD> is the Sunday that starts GPS week <WWWW>, and records its
# HTTP HEAD Content-Length, Last-Modified and ETag. Weeks without such a file
# are skipped (no name guessing). The old short-name eurWWWW7.tro.Z (TRO 0.01)
# files are deliberately not considered.
#
# EXCLUDE_WEEKS lists weeks whose upstream file is truncated: the gzip stream
# is valid, but the text stops inside the TROP/SOLUTION block, with no
# -TROP/SOLUTION and no %=ENDTRO line. Seen on the 2026-12-23 download:
# 2138 (EUR0OPSFIN_20203620000, 454125 B, ends mid-record at 2021:002:45000)
# and 2337 (EUR0OPSFIN_20242940000, 572424 B, ends at 2024:296:81000). A
# truncated week is not a complete natural record, so it is left out
# rather than emitted partially.
#
# Metadata only (directory listings + HEAD). Output: $RECIPE_DIR/sources.tsv
# (or $1). Run by the recipe author; download.sh only reads sources.tsv.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-$RECIPE_DIR/sources.tsv}"
BASE="https://igs.bkg.bund.de/root_ftp/EUREF/products"
WEEK_MIN="${WEEK_MIN:-2025}"
UA="openzl-public-datasets-epn-tro/1.0"
EXCLUDE_WEEKS=" 2138 2337 "

top="$(curl -fsS --max-time 120 --retry 8 --retry-delay 5 --retry-all-errors --user-agent "$UA" "$BASE/")"
WEEK_MAX="$(printf '%s' "$top" | grep -o -E 'href="[0-9]{4}/"' | grep -o -E '[0-9]{4}' | sort -n | tail -1)"
echo "weeks $WEEK_MIN..$WEEK_MAX" >&2

tmp="$OUT.part"
printf 'gps_week\tfilename\tsize_bytes\tlast_modified\tetag\turl\n' > "$tmp"
n=0
for ((w = WEEK_MIN; w <= WEEK_MAX; w++)); do
  ww="$(printf '%04d' "$w")"
  case "$EXCLUDE_WEEKS" in *" $ww "*) echo "skip $ww (upstream file truncated, excluded)" >&2; continue ;; esac
  # Sunday of GPS week w: 1980-01-06 + 7*w days.
  start="$(date -u -d "1980-01-06 +$((7 * w)) days" +%Y%j)"
  name="EUR0OPSFIN_${start}0000_07D_01H_TRO.TRO.gz"
  listing="$(curl -fsS --max-time 120 --retry 8 --retry-delay 5 --retry-all-errors --user-agent "$UA" "$BASE/$ww/")" || { echo "FATAL: cannot list week $ww" >&2; exit 1; }
  hits="$(printf '%s' "$listing" | grep -o -E 'href="EUR0OPSFIN_[0-9]{11}_07D_01H_TRO\.TRO\.gz"' | sort -u || true)"
  [ -n "$hits" ] || { echo "skip $ww (no weekly EUR0OPSFIN TRO)" >&2; continue; }
  if [ "$hits" != "href=\"$name\"" ]; then
    echo "FATAL: week $ww lists unexpected weekly TRO file(s): $hits (expected $name)" >&2
    exit 1
  fi
  url="$BASE/$ww/$name"
  head="$(curl -fsSI --max-time 120 --retry 8 --retry-delay 5 --retry-all-errors --user-agent "$UA" "$url" | tr -d '\r')"
  size="$(printf '%s\n' "$head" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  lm="$(printf '%s\n' "$head" | awk 'tolower($1)=="last-modified:"{sub(/^[^:]*: /,""); v=$0} END{print v}')"
  etag="$(printf '%s\n' "$head" | awk 'tolower($1)=="etag:"{v=$2} END{print v}' | tr -d '"')"
  case "$size" in ''|*[!0-9]*) echo "FATAL: no Content-Length for $url" >&2; exit 1 ;; esac
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$ww" "$name" "$size" "$lm" "$etag" "$url" >> "$tmp"
  n=$((n + 1))
  echo "keep $ww $name $size" >&2
done
mv "$tmp" "$OUT"
echo "wrote $OUT files=$n bytes=$(awk -F'\t' 'NR>1{s+=$3} END{print s}' "$OUT")" >&2
