#!/usr/bin/env bash
# Documentation / re-pinning helper (not part of the download path).
#
# Selection rule (deterministic):
#   1. Candidate dates: every 5th day from 2021-01-01 through 2025-12-31
#      (2021-01-01, 2021-01-06, ..., 2025-12-27; 366 dates), cycle 00 UTC,
#      file gefs.<yyyymmdd>/00/chem/pgrb2ap25/gefs.chem.t00z.a2d_0p25.f000.grib2.
#      A missing .idx is FATAL (no silent substitution of another day).
#   2. In each file, the total-AOD-at-550-nm message is identified by its
#      SECTION 4 contents, not by idx text or message number: for every idx line
#      whose variable is AOTK (case-insensitive; the label case changed between
#      years) the first 400 bytes of the message are range-fetched and parsed;
#      exactly one must carry template 4.48, category 20, number 102, aerosol
#      type 62000 (Total aerosol), wavelength interval 545-565 nm, f000.
#   3. Keep the date only if that message is packed with binary scale E=13 and
#      decimal scale D=8 (one fixed code lattice, AOD step 8.192e-5). Other
#      (E,D) pairs are skipped and listed on stderr.
# Output: plan rows (date, message_number, offset, length = next idx offset -
# offset, sha256 '-') on stdout; every candidate date with its E/D/nbits as a
# '#all' line on stderr. scripts/plan.tsv was produced from this rule on
# 2026-12-22 (366/366 dates present, 128 kept; see scripts/candidates_all.tsv).
# The sha256 column is pinned afterwards from the first realized download.
#
# usage: bash discover.sh [jobs] > plan.tsv 2> candidates.log
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
JOBS="${1:-8}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
export RECIPE_DIR TMP
export BASE="https://noaa-gefs-pds.s3.amazonaws.com"

one_date() {
  local d="$1" parser="$RECIPE_DIR/scripts/gefs_aod_grib2.py"
  local url="$BASE/gefs.$d/00/chem/pgrb2ap25/gefs.chem.t00z.a2d_0p25.f000.grib2"
  local idx="$TMP/$d.idx" hits=0 row=""
  if ! curl -fsS --retry 5 --retry-delay 5 --max-time 60 -o "$idx" "$url.idx"; then
    echo "FATAL $d: chem .idx missing ($url.idx)" > "$TMP/$d.out"; return 0
  fi
  while read -r msgno off len; do
    curl -fsS --retry 5 --retry-delay 5 --max-time 60 -r "$off-$((off + 399))" -o "$TMP/$d.$msgno.hdr" "$url"
    local js
    js="$(python3 -I "$parser" hdr "$TMP/$d.$msgno.hdr")"
    if python3 -I -c 'import json,sys; sys.exit(0 if json.loads(sys.argv[1])["is_total_aod550"] else 1)' "$js"; then
      hits=$((hits + 1))
      row="$(python3 -I -c 'import json,sys; j=json.loads(sys.argv[1]); print(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5], j["E"], j["D"], j["nbits"], j["extra_octets"], j["reference_time"])' "$js" "$d" "$msgno" "$off" "$len")"
    fi
  done < <(python3 -I "$parser" aotk-candidates "$idx" "$d")
  if [[ $hits -ne 1 ]]; then
    echo "FATAL $d: $hits section-4 matches for total AOD 550 nm" > "$TMP/$d.out"; return 0
  fi
  echo "OK $row" > "$TMP/$d.out"
}
export -f one_date

python3 -I -c '
import datetime as dt
d = dt.date(2021, 1, 1)
while d <= dt.date(2025, 12, 31):
    print(d.strftime("%Y%m%d")); d += dt.timedelta(days=5)
' > "$TMP/dates.txt"
xargs -P "$JOBS" -I{} bash -c 'one_date "$@"' _ {} < "$TMP/dates.txt"

printf 'date\tmessage_number\toffset\tlength\tsha256\n'
fatal=0
while read -r d; do
  read -r status rest < "$TMP/$d.out"
  if [[ "$status" != "OK" ]]; then echo "$status $rest" >&2; fatal=1; continue; fi
  read -r dd msgno off len e dsc nbits extra ref <<< "$rest"
  [[ "$ref" == "${d}000000" ]] || { echo "FATAL $d: reference time $ref" >&2; fatal=1; continue; }
  echo "#all $d msg=$msgno E=$e D=$dsc nbits=$nbits extra=$extra" >&2
  if [[ "$e" == 13 && "$dsc" == 8 ]]; then
    printf '%s\t%s\t%s\t%s\t-\n' "$d" "$msgno" "$off" "$len"
  else
    echo "skip $d (E=$e D=$dsc)" >&2
  fi
done < "$TMP/dates.txt"
[[ $fatal -eq 0 ]] || { echo "discover: missing or ambiguous dates (see above)" >&2; exit 1; }
