#!/usr/bin/env bash
# Discover the TAIFEX "previous 30 trading days" per-trade OPTIONS files at run
# time, fetch every completed OptionsDaily_YYYY_MM_DD.zip (CSV variant)
# resumably, and validate each payload (zip magic, single CSV member with the
# expected name, CRC, cp950 header with the 9 expected columns, TXO rows on the
# tick lattice, complete regular session). Writes downloads/<id>/sources.tsv
# with size, SHA-256, Last-Modified and member CRC-32 of every accepted zip.
#
# TAIFEX keeps only a rolling ~30-trading-day window; older dates answer with
# an HTML page (HTTP 200 after a redirect). The exact day set realized by a run
# therefore cannot be fetched again later; sources.tsv records it.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="taifex_txo_option_trade_premium_decipoints_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
LISTING_URL="https://www.taifex.com.tw/cht/3/dlOptPrevious30DaysSalesData"
ZIP_BASE="https://www.taifex.com.tw/file/taifex/Dailydownload/OptionsDailydownloadCSV"
UA="openzl-public-datasets-collection/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. Listing page (small HTML, ~300 KB).
curl --fail --location --silent --show-error --retry 5 --retry-delay 5 --retry-all-errors \
  --max-time 180 --user-agent "$UA" --output "$DOWNLOAD_DIR/listing.html.part" "$LISTING_URL"
mv "$DOWNLOAD_DIR/listing.html.part" "$DOWNLOAD_DIR/listing.$RUN_TS.html"
cp "$DOWNLOAD_DIR/listing.$RUN_TS.html" "$DOWNLOAD_DIR/listing.latest.html"
python3 -I "$RECIPE_DIR/scripts/taifex_txo.py" parse-listing --listing "$DOWNLOAD_DIR/listing.latest.html" \
  > "$DOWNLOAD_DIR/listing_dates.txt"
mapfile -t DATES < "$DOWNLOAD_DIR/listing_dates.txt"
(( ${#DATES[@]} >= 15 )) || { echo "listing yields too few dates" >&2; exit 1; }
echo "listing: ${#DATES[@]} dates ${DATES[0]} .. ${DATES[-1]}"

# Headers of the final response of a (possibly redirected) one-byte range GET.
last_headers() {
  awk 'BEGIN{IGNORECASE=1} /^HTTP\//{buf=""} {buf=buf $0 "\n"} END{printf "%s", buf}' "$1" | tr -d '\r'
}

fetched=0
skipped=0
for d in "${DATES[@]}"; do
  name="OptionsDaily_$d.zip"
  url="$ZIP_BASE/$name"
  target="$DOWNLOAD_DIR/$name"
  if [[ -f "$target" && -f "$DOWNLOAD_DIR/OptionsDaily_$d.headers" ]]; then
    echo "cache_hit $name bytes=$(stat -c %s "$target")"
    continue
  fi
  hdr="$DOWNLOAD_DIR/OptionsDaily_$d.probe"
  curl --fail --location --silent --show-error --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 120 --user-agent "$UA" --range 0-0 --dump-header "$hdr" --output /dev/null "$url"
  headers="$(last_headers "$hdr")"
  rm -f "$hdr"
  ctype="$(printf '%s\n' "$headers" | sed -n 's/^[Cc]ontent-[Tt]ype: *//p' | tr 'A-Z' 'a-z')"
  lmod="$(printf '%s\n' "$headers" | sed -n 's/^[Ll]ast-[Mm]odified: *//p')"
  total="$(printf '%s' "$headers" | awk -F'/' 'tolower($0) ~ /^content-range:/{print $2}')"
  if [[ "$ctype" != application/zip* ]]; then
    echo "skip $name: content-type '$ctype' (expired from the rolling window?)"
    skipped=$((skipped + 1)); continue
  fi
  [[ "$total" =~ ^[0-9]+$ ]] || { echo "no total size for $name" >&2; exit 1; }
  [[ -n "$lmod" ]] || { echo "no Last-Modified for $name" >&2; exit 1; }
  # A file is complete only once rewritten after the regular session (closes
  # 13:45 Taipei = 05:45 UTC); completed files observed at ~08:40-08:55 UTC.
  lm_epoch="$(date -u -d "$lmod" +%s)"
  close_epoch="$(date -u -d "${d//_/-} 06:00:00" +%s)"
  if (( lm_epoch < close_epoch )); then
    echo "skip $name: Last-Modified '$lmod' precedes the regular-session close (in-progress file)"
    skipped=$((skipped + 1)); continue
  fi
  part="$target.part"
  if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$total" ]]; then rm -f "$part"; fi
  echo "fetch $name bytes=$total last_modified='$lmod'"
  curl --fail --location --silent --show-error --continue-at - --retry 10 --retry-delay 5 \
    --retry-all-errors --speed-limit 1024 --speed-time 120 --max-filesize 100000000 \
    --user-agent "$UA" --output "$part" "$url"
  actual="$(stat -c %s "$part")"
  if [[ "$actual" != "$total" ]]; then
    echo "size mismatch $name expected=$total actual=$actual; removing partial" >&2
    rm -f "$part"; exit 1
  fi
  if [[ "$(head -c 4 "$part" | od -An -tx1 | tr -d ' \n')" != "504b0304" ]]; then
    echo "$name is not a zip payload; removing" >&2
    rm -f "$part"; exit 1
  fi
  mv "$part" "$target"
  printf '%s\n' "$lmod" > "$DOWNLOAD_DIR/OptionsDaily_$d.headers"
  fetched=$((fetched + 1))
done
echo "fetched=$fetched skipped=$skipped"

# 2. Semantic validation of every zip present; writes sources.tsv.
python3 -I "$RECIPE_DIR/scripts/taifex_txo.py" check-download --data-root "$DATA_ROOT"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
