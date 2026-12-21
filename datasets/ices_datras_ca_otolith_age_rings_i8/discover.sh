#!/usr/bin/env bash
# Resolve the pinned (survey, year, quarter) list in resources.tsv from the
# official DATRAS XML web services (getSurveyList -> getSurveyYearList ->
# getSurveyYearQuarterList). Small metadata calls only; no data download.
#
# Scope rule (one rule for every survey; documented in README.md and
# manifest.toml): the ICES-coordinated otter-trawl bottom-trawl surveys, i.e.
#   - the 13 IBTS surveys coordinated by IBTSWG (North Sea IBTS and the
#     north-eastern Atlantic IBTS surveys), and
#   - the Baltic International Trawl Survey BITS (coordinated by WGBIFS,
#     TV3 otter trawls),
# survey years <= MAX_YEAR (2025): the current year is still being uploaded
# and NS-IBTS already lists a placeholder 2027.
# Excluded: beam-trawl surveys (BTS, BTS-VIII, BTS-GSA17, DYFS, SNS), the
# deep-water survey DWS (long-lived deep-water species, ages can exceed 100),
# Test-DATRAS, and the remaining special-purpose surveys (Can-Mar, CODS-Q4,
# FR-WCGFS, IE-IAMS, IS-IDPS, NL-BSAS, NS-IDPS, NSSS, SE-SOUND).
#
# Usage: bash discover.sh   (rewrites resources.tsv next to this script)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WS="https://datras.ices.dk/WebServices/DATRASWebService.asmx"
MAX_YEAR="${MAX_YEAR:-2025}"
KEEP="NS-IBTS EVHOE FR-CGFS IE-IGFS NIGFS PT-IBTS ROCKALL SCOROC SCOWCGFS SP-ARSA SP-NORTH SP-PORC SWC-IBTS BITS"
UA="openzl-public-datasets-ices-datras/1.0"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

fetch() { curl -fsS --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 --user-agent "$UA" "$1"; }

fetch "$WS/getSurveyList" > "$TMP/surveys.xml"
listed="$(grep -o '<Survey>[^<]*' "$TMP/surveys.xml" | sed 's/<Survey>//; s/ *$//' | sort -u)"

out="$TMP/resources.tsv"
{
  echo "# survey	year	quarter"
  echo "# Resolved $(date -u +%Y-%m-%d) from $WS (getSurveyList/getSurveyYearList/getSurveyYearQuarterList); surveys: $KEEP; years <= $MAX_YEAR"
} > "$out"

for s in $KEEP; do
  if ! grep -qx -- "$s" <<<"$listed"; then
    echo "FATAL: survey $s not in getSurveyList" >&2; exit 1
  fi
  years="$(fetch "$WS/getSurveyYearList?survey=$s" | grep -o '<Year>[0-9]*' | sed 's/<Year>//' | sort -n -u)"
  for y in $years; do
    [ "$y" -le "$MAX_YEAR" ] || continue
    qs="$(fetch "$WS/getSurveyYearQuarterList?survey=$s&year=$y" | grep -o '<Quarter>[0-9]*' | sed 's/<Quarter>//' | sort -n -u)"
    for q in $qs; do printf '%s\t%s\t%s\n' "$s" "$y" "$q" >> "$out"; done
    sleep 0.3
  done
  echo "survey=$s years=$(echo $years | wc -w)" >&2
done

mv "$out" "$RECIPE_DIR/resources.tsv"
echo "wrote $RECIPE_DIR/resources.tsv rows=$(grep -vc '^#' "$RECIPE_DIR/resources.tsv")" >&2
