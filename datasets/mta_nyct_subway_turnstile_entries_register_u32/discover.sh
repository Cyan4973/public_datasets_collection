#!/usr/bin/env bash
# Authoring-time discovery: resolve the pinned week list weeks.tsv.
#
# NOT part of the download/build/verify contract (download.sh reads the
# committed weeks.tsv). Re-run only to re-derive or audit the selection:
#   bash discover.sh <scratch_dir>      # writes <scratch_dir>/weeks.tsv
#
# Selection rule (value-independent, documented in README.md):
#   For every calendar month 2014-02 .. 2022-12, walk the Saturdays of that
#   month in ascending order and take the first Saturday S such that
#     (a) the audit dates S .. S+6 all lie inside the date span of ONE of the
#         nine yearly "MTA Subway Turnstile Usage Data: YYYY" views,
#     (b) every one of those 7 dates has at least one row in that view
#         (the portal is missing whole weekly files, e.g. 2017-02-04..10),
#     (c) no (c_a, unit, scp, date, time, description) key occurs more than
#         once in the week (three weeks - 2015-01-03, 2020-08-01,
#         2020-10-03 - were loaded twice into the portal and are skipped).
#   Months with no such Saturday are skipped (none at authoring time).
# For each selected week the server count(*), count(entries), min, max and
# sum of entries are pinned; download.sh re-checks all of them.
set -euo pipefail
OUT="${1:?usage: discover.sh <scratch_dir>}"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mkdir -p "$OUT"
CURL=(curl --fail --silent --show-error --location --max-time 600 --retry 10 --retry-delay 5 --retry-all-errors)
HOST="https://data.ny.gov"
VIEWS="2014:i55r-43gk 2015:ug6q-shqc 2016:ekwu-khcy 2017:v5y5-mwpb 2018:bjcb-yee3 2019:xfn5-qji9 2020:py8k-a8wg 2021:uu7b-3kff 2022:k7j9-jnct"

for yv in $VIEWS; do
  v="${yv#*:}"
  "${CURL[@]}" --get --output "$OUT/dates_$v.json" "$HOST/resource/$v.json" \
    --data-urlencode '$select=date,count(*) as n' --data-urlencode '$group=date' \
    --data-urlencode '$order=date' --data-urlencode '$limit=50000'
done

python3 -I "$RECIPE_DIR/scripts/mta.py" candidates --dates-dir "$OUT" > "$OUT/candidates.tsv"
: > "$OUT/checked.tsv"
# candidates.tsv: month  saturday  view  desc_col  dates_ok(0/1)
while IFS=$'\t' read -r month sat view dcol ok; do
  if awk -F'\t' -v m="$month" '$1==m && $4=="selected"{f=1} END{exit !f}' "$OUT/checked.tsv"; then
    continue
  fi
  if [ "$ok" != "1" ]; then
    printf '%s\t%s\t%s\tmissing_dates\n' "$month" "$sat" "$view" >> "$OUT/checked.tsv"; continue
  fi
  end="$(date -u -d "$sat +7 day" +%F)"
  where="date>='${sat}T00:00:00' AND date<'${end}T00:00:00'"
  "${CURL[@]}" --get --output "$OUT/dup_$sat.json" "$HOST/resource/$view.json" \
    --data-urlencode '$select=count(*) as n' --data-urlencode "\$where=$where" \
    --data-urlencode "\$group=c_a,unit,scp,date,time,$dcol" \
    --data-urlencode '$having=count(*)>1' --data-urlencode '$limit=50000'
  ndup="$(python3 -I -c 'import json,sys; print(len(json.load(open(sys.argv[1]))))' "$OUT/dup_$sat.json")"
  if [ "$ndup" != "0" ]; then
    printf '%s\t%s\t%s\tduplicate_keys:%s\n' "$month" "$sat" "$view" "$ndup" >> "$OUT/checked.tsv"; continue
  fi
  "${CURL[@]}" --get --output "$OUT/stats_$sat.json" "$HOST/resource/$view.json" \
    --data-urlencode '$select=count(*) as n, count(entries) as ne, min(entries) as mn, max(entries) as mx, sum(entries) as s' \
    --data-urlencode "\$where=$where"
  printf '%s\t%s\t%s\tselected\n' "$month" "$sat" "$view" >> "$OUT/checked.tsv"
done < "$OUT/candidates.tsv"

python3 -I "$RECIPE_DIR/scripts/mta.py" write-weeks --scratch "$OUT" --out "$OUT/weeks.tsv"
echo "wrote $OUT/weeks.tsv ($(($(wc -l < "$OUT/weeks.tsv") - 1)) weeks); decisions in $OUT/checked.tsv"
