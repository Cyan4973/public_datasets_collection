#!/usr/bin/env bash
# Documents how selection.tsv and probe_report.txt were resolved (run once at
# authoring time, 2026-12-21). Not part of download/build/verify; writes only
# to a scratch directory. For each grid slot it POSTs 48 one-minute windows
# (one every 30 min, ~0.12-0.3 MB of miniSEED) for the grid day, then for the
# next day, ... up to grid day + 9, stopping at the first day whose probe has
# >= 90% of samples in >= 90% of the windows. The fdsnws availability service
# is retired, and the 02.BHU channel epochs are only a coarse guide (one epoch
# runs 2022-12-13..2023-12-31 with no data behind it).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-/tmp/autocollect/earthscope_xb_elyse_insight_seis_vbb_velocity_bhu_counts_i32/discover}"
BASE="https://service.earthscope.org/fdsnws"
TOOL="$RECIPE_DIR/scripts/insight_bhu_mseed.py"
mkdir -p "$OUT/probe"
curl -fsSL --max-time 120 -o "$OUT/xb_elyse_02_bhu_channels.txt" \
  "$BASE/station/1/query?net=XB&sta=ELYSE&loc=02&cha=BHU&level=channel&format=text&nodata=404"
declare -A done_slot=()
python3 -I "$TOOL" probe-days | while read -r slot gday day; do
  [[ -n "${done_slot[$slot]:-}" ]] && continue
  f="$OUT/probe/$day.mseed"
  if [[ ! -e "$f" ]]; then
    python3 -I "$TOOL" probe-body --days "$day" --out "$OUT/probe/$day.body" > /dev/null
    code="$(curl -sS --retry 3 --retry-delay 5 --max-time 300 --data-binary @"$OUT/probe/$day.body" \
            -o "$f.part" -w '%{http_code}' "$BASE/dataselect/1/query" || true)"
    case "$code" in 200) mv "$f.part" "$f" ;; 204|404) : > "$f"; rm -f "$f.part" ;; *) rm -f "$f.part"; echo "HTTP $code $day" >&2; continue ;; esac
  fi
  if python3 -I "$TOOL" probe-check --day "$day" --probe "$f"; then done_slot[$slot]=1; fi
done
python3 -I "$TOOL" plan --probe "$OUT"/probe/*.mseed --out "$OUT/selection.tsv" > "$OUT/probe_report.txt"
tail -1 "$OUT/probe_report.txt"
echo "wrote $OUT/selection.tsv and $OUT/probe_report.txt (copy to $RECIPE_DIR to re-pin)"
