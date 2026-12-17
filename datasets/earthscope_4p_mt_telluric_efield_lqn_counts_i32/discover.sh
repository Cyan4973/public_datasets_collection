#!/usr/bin/env bash
# Author-time discovery (not part of download/build): reproduces selection.tsv.
#
# 1. fetch the 4P LQN fdsnws-station channel listing
# 2. loop: run `mt_mseed.py select` (excluding epochs in excluded_epochs.tsv),
#    probe four 1-hour dataselect windows per selected epoch (at 10/35/60/85 %
#    of the epoch, about 12 KB each), and append every epoch with a 404 or a
#    non-miniSEED reply in any window to excluded_epochs.tsv; repeat until the
#    selection is stable.
#
# Writes into a scratch directory (default /tmp/autocollect/<id>/discover);
# copy the resulting selection.tsv / excluded_epochs.tsv into the recipe.
set -euo pipefail
DATASET_ID="earthscope_4p_mt_telluric_efield_lqn_counts_i32"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${1:-/tmp/autocollect/$DATASET_ID/discover}"
TOOL="$RECIPE_DIR/scripts/mt_mseed.py"
BASE="https://service.earthscope.org/fdsnws"
mkdir -p "$WORK/station" "$WORK/probe"
EXCL="$WORK/excluded_epochs.tsv"
[[ -f "$EXCL" ]] || printf 'station\tstart\treason\n' > "$EXCL"

if [[ ! -s "$WORK/station/station_4P_LQN.txt" ]]; then
  curl -fsSL --retry 5 --max-time 300 -o "$WORK/station/station_4P_LQN.txt" \
    "$BASE/station/1/query?net=4P&cha=LQN&level=channel&format=text&nodata=404"
fi

for round in 1 2 3 4 5 6 7 8; do
  python3 -I "$TOOL" select --station-dir "$WORK/station" --exclude "$EXCL" > "$WORK/selection.tsv"
  added=0
  while IFS=$'\t' read -r sta cha start end _rest; do
    [[ "$sta" == "station" ]] && continue
    key="${sta}_$(echo "${start%%.*}" | tr -d ':-')"
    [[ -f "$WORK/probe/$key.ok" ]] && continue
    bad=""
    while read -r a b; do
      code=$(curl -sS --retry 3 --max-time 120 -o "$WORK/probe/$key.part" -w '%{http_code}' \
        "$BASE/dataselect/1/query?net=4P&sta=$sta&loc=--&cha=$cha&start=$a&end=$b&nodata=404" || echo 000)
      if [[ "$code" != 200 ]] || ! head -c 8 "$WORK/probe/$key.part" | grep -Eq '^[0-9 ]{6}[DRQM]'; then
        bad="http_${code}_window_${a}"
        break
      fi
    done < <(python3 -I -c '
import datetime as d, sys
s, e = (d.datetime.fromisoformat(x[:19]) for x in sys.argv[1:3])
for f in (0.10, 0.35, 0.60, 0.85):
    t = s + (e - s) * f
    t = t.replace(microsecond=0)
    print(t.strftime("%Y-%m-%dT%H:%M:%S"), (t + d.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S"))
' "$start" "$end")
    rm -f "$WORK/probe/$key.part"
    if [[ -n "$bad" ]]; then
      printf '%s\t%s\t%s\n' "$sta" "$start" "$bad" >> "$EXCL"
      added=$((added + 1))
      echo "round $round exclude $sta $start $bad"
    else
      touch "$WORK/probe/$key.ok"
    fi
  done < "$WORK/selection.tsv"
  echo "round $round: $added new exclusions"
  [[ "$added" -eq 0 ]] && break
done
echo "selection: $WORK/selection.tsv  exclusions: $EXCL"
