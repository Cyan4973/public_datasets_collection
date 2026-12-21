#!/usr/bin/env bash
# Fetch and validate one hourly SPaT shard. Argument: one TSV line from
# `dlcheck.py shards` (iid, day, hour, pinned rows, file name, $where).
# Uses DOWNLOAD_DIR, RECIPE_DIR, BASE and VIEW exported by download.sh.
set -uo pipefail
IFS=$'\t' read -r iid day hour n fname where <<< "$1"
CHECK=(python3 -B -I "$RECIPE_DIR/scripts/dlcheck.py")
dest="$DOWNLOAD_DIR/$fname"

if "${CHECK[@]}" cached "$dest"; then
  echo "cached $fname"
  exit 0
fi
rm -f "$dest" "$dest.ok"
for attempt in 1 2 3 4 5 6; do
  rm -f "$dest.part"
  echo "[$(date -Is)] fetch $fname ($n rows, attempt $attempt)"
  # Accept-Encoding: gzip (not --compressed) keeps the bytes compressed on disk.
  # No --max-time: stalls are caught by --speed-limit/--speed-time.
  if curl -fsS -L --retry 5 --retry-delay 15 --retry-all-errors --connect-timeout 60 \
        --speed-limit 1024 --speed-time 300 \
        -H 'Accept-Encoding: gzip' -G "$BASE/resource/$VIEW.csv" \
        --data-urlencode "\$select=$("${CHECK[@]}" select)" \
        --data-urlencode "\$where=$where" \
        --data-urlencode '$order=tmstp_utc,msg_id' \
        --data-urlencode '$limit=1000000' \
        -o "$dest.part" </dev/null; then
    if out="$("${CHECK[@]}" shard "$dest.part" "$iid" "$day" "$hour" "$n")"; then
      mv "$dest.part" "$dest"
      printf '%s\n' "$out" > "$dest.ok"
      echo "ok $fname $(stat -c %s "$dest") bytes"
      exit 0
    fi
  fi
  sleep $((attempt * 20))
done
rm -f "$dest.part"
echo "FAILED $fname after 6 attempts" >&2
exit 1
