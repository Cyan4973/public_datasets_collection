#!/usr/bin/env bash
# Fetch the ENTRIES register column of every audit row of the 107 pinned
# Saturday-to-Friday weeks (weeks.tsv) from the nine yearly
# "MTA Subway Turnstile Usage Data: YYYY" Socrata views on data.ny.gov,
# in the original MTA file order (c_a, unit, scp, date, time, description),
# with :id as final tiebreak so $offset paging is deterministic.
#
# Per week:
#   1. server aggregates count(*), count(entries), min, max, sum(entries) with
#      the exact same $where as the data pages must equal the pins in
#      weeks.tsv (the views are retired/static; rowsUpdatedAt is pinned too);
#   2. the duplicate-key query ($group by the full audit key, $having
#      count(*)>1) must return [] (no double-loaded weekly file);
#   3. pages of $limit=50000 via $offset; every page validated (exact header,
#      one quoted unsigned integer < 2^32 per row); paging stops at the first
#      short page;
#   4. the concatenated pages must reproduce the pinned row count, min, max
#      and sum exactly, else the week is refetched (3 attempts) and finally
#      the run fails.
# Per-page size and sha256 are recorded in downloads/<id>/<week>/week_summary.json.
# Also fetched: the 9 view metadata records (name, attribution, columns,
# rowsUpdatedAt, absence of a restrictive license field) and the OPEN-NY
# Terms of Use PDF (the permissive-reuse sentence is re-checked).
set -euo pipefail
shopt -s inherit_errexit

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mta_nyct_subway_turnstile_entries_register_u32"
HOST="https://data.ny.gov"
TOU_URL="$HOST/download/77gx-ii52/application/pdf"
TOU_SHA256="9437c849705d58df008f01fc23f404444becce6b86676adc3974f9160a4cb650"
PAGE_LIMIT=50000
MAX_ATTEMPTS=3
WEEKS="$RECIPE_DIR/weeks.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="python3 -I $RECIPE_DIR/scripts/mta.py"

mkdir -p "$DOWNLOAD_DIR/views" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID weeks=$(($(wc -l < "$WEEKS") - 1))"

# Set the UA with -A, not -H "User-Agent: ...": curl 7.76 emits a malformed
# "(nil)Proxy-Connection" CONNECT line when following the ToU redirect to S3
# through an HTTPS proxy with a custom -H User-Agent, which the proxy rejects (400).
UA="openzl-public-datasets-collection (recipe $DATASET_ID)"
CURL_SMALL=(curl --fail --silent --show-error --location --max-time 600
  --retry 10 --retry-delay 5 --retry-all-errors -A "$UA")
# Data pages: stall-based limits, no hard --max-time.
CURL_PAGE=(curl --fail --silent --show-error --location --compressed
  --retry 10 --retry-delay 5 --retry-all-errors
  --speed-limit 1024 --speed-time 120 --connect-timeout 60 -A "$UA")

# ---- rights + view metadata ------------------------------------------------
"${CURL_SMALL[@]}" --output "$DOWNLOAD_DIR/open_ny_terms_of_use.pdf.part" "$TOU_URL"
python3 -I - "$DOWNLOAD_DIR/open_ny_terms_of_use.pdf.part" "$TOU_SHA256" <<'PY'
import hashlib, re, sys, zlib
p, pinned = sys.argv[1], sys.argv[2]
d = open(p, "rb").read()
if not d.startswith(b"%PDF-"):
    sys.exit("FATAL: OPEN-NY Terms of Use is not a PDF")
sha = hashlib.sha256(d).hexdigest()
streams = []
for m in re.finditer(rb"stream\r?\n(.*?)endstream", d, re.S):
    try:
        streams.append(zlib.decompress(m.group(1)))
    except Exception:
        pass
text = b"".join(re.findall(rb"\((.*?)(?<!\\)\)", b"".join(streams))).decode("latin1")
text = re.sub(r"\s+", " ", text)
for quote in ("Then use our government information however you wish",
              "do not contain restrictions requiring members of the public to use attribution"):
    if quote not in text:
        sys.exit(f"FATAL: OPEN-NY Terms of Use no longer contains {quote!r}")
print(f"OPEN-NY Terms of Use ok bytes={len(d)} sha256={sha}" + ("" if sha == pinned else f" (differs from authoring-time {pinned}; quotes still present)"))
PY
mv "$DOWNLOAD_DIR/open_ny_terms_of_use.pdf.part" "$DOWNLOAD_DIR/open_ny_terms_of_use.pdf"

for vid in $(tail -n +2 "$WEEKS" | cut -f4 | sort -u); do
  "${CURL_SMALL[@]}" --output "$DOWNLOAD_DIR/views/$vid.json.part" "$HOST/api/views/$vid.json"
  $PY check-view --file "$DOWNLOAD_DIR/views/$vid.json.part" --view "$vid"
  mv "$DOWNLOAD_DIR/views/$vid.json.part" "$DOWNLOAD_DIR/views/$vid.json"
done

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  tail -n +2 "$WEEKS" | cut -f1 | while read -r wk; do rm -rf "${DOWNLOAD_DIR:?}/$wk"; done
fi

# ---- weeks -------------------------------------------------------------------
fetch_week() {  # fetch_week <week_start> <week_end_excl> <view> <desc_col>
  local wk="$1" end="$2" view="$3" dcol="$4" wdir="$DOWNLOAD_DIR/$1" attempt
  local where="date>='${wk}T00:00:00' AND date<'${end}T00:00:00'"
  local order="c_a,unit,scp,date,time,$dcol,:id"
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    rm -rf "$wdir"; mkdir -p "$wdir"
    local fetched_utc offset=0 page=0 rows pf total=0
    fetched_utc="$(date -u -Is)"
    "${CURL_SMALL[@]}" --get --output "$wdir/.stats.json" "$HOST/resource/$view.json" \
      --data-urlencode '$select=count(*) as n, count(entries) as ne, min(entries) as mn, max(entries) as mx, sum(entries) as s' \
      --data-urlencode "\$where=$where"
    $PY check-stats --file "$wdir/.stats.json" --week "$wk" --weeks "$WEEKS"
    "${CURL_SMALL[@]}" --get --output "$wdir/.dup.json" "$HOST/resource/$view.json" \
      --data-urlencode '$select=count(*) as n' --data-urlencode "\$where=$where" \
      --data-urlencode "\$group=c_a,unit,scp,date,time,$dcol" \
      --data-urlencode '$having=count(*)>1' --data-urlencode '$limit=10'
    $PY check-nodup --file "$wdir/.dup.json" --week "$wk"
    while :; do
      page=$((page + 1))
      pf="$wdir/$(printf 'page_%05d.csv' "$page")"
      "${CURL_PAGE[@]}" --get --output "$pf.part" "$HOST/resource/$view.csv" \
        --data-urlencode '$select=entries' \
        --data-urlencode "\$where=$where" \
        --data-urlencode "\$order=$order" \
        --data-urlencode "\$limit=$PAGE_LIMIT" \
        --data-urlencode "\$offset=$offset"
      rows="$($PY validate-page --file "$pf.part" --limit "$PAGE_LIMIT")"
      case "$rows" in ''|*[!0-9]*) echo "FATAL: no row count for $pf" >&2; exit 1 ;; esac
      if [ "$rows" = "0" ]; then rm -f "$pf.part"; break; fi
      mv "$pf.part" "$pf"
      total=$((total + rows)); offset=$((offset + PAGE_LIMIT))
      if [ "$rows" -lt "$PAGE_LIMIT" ]; then break; fi
    done
    rm -f "$wdir/.stats.json" "$wdir/.dup.json"
    echo "week=$wk view=$view attempt=$attempt pages=$(ls "$wdir" | grep -c '^page_') rows=$total"
    if $PY week-summary --week-dir "$wdir" --week "$wk" --weeks "$WEEKS" --fetched-utc "$fetched_utc"; then
      return 0
    fi
    echo "week=$wk attempt=$attempt did not reproduce the pinned aggregates; refetching"
    sleep 20
  done
  echo "FATAL: week $wk never matched its pinned aggregates after $MAX_ATTEMPTS attempts" >&2
  exit 1
}

n_done=0
while IFS=$'\t' read -r -u 3 wk end year view dcol rest; do
  [ "$wk" = "week_start" ] && continue
  if [ -s "$DOWNLOAD_DIR/$wk/week_summary.json" ]; then
    echo "cache_hit week=$wk"
  else
    fetch_week "$wk" "$end" "$view" "$dcol"
  fi
  n_done=$((n_done + 1))
done 3< "$WEEKS"

echo "[$(date -Is)] download done dataset=$DATASET_ID weeks=$n_done bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
