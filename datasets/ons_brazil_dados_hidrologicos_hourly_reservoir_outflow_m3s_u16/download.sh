#!/usr/bin/env bash
# Download the ONS "Dados Hidráulicos por Reservatório – Base horária"
# (CKAN dados_hidrologicos_ho) resources for
# ons_brazil_dados_hidrologicos_hourly_reservoir_outflow_m3s_u16:
#   * the CKAN package_show JSON (license + listing check, ~0.4 MB, not pinned)
#   * 94 monthly parquet files DADOS_HIDROLOGICOS_HO_2019_01 .. 2026_10
#     (sources.tsv: size + single-part S3 ETag = MD5), 114,470,039 bytes
#   * 3 monthly CSV serializations (2019_01, 2023_06, 2026_10; size + multipart
#     ETag), 53,120,262 bytes, used only by verify.sh as an independent check
#   * the JSON data dictionary (1,840 bytes, size + MD5)
# Total pinned 167,592,141 bytes. Public anonymous S3 bucket ons-aws-prod-opendata.
#
# The data are "não consistidos" and ONS states they "podem ser atualizados
# após a sua publicação". An object whose ETag/size differs from sources.tsv is
# therefore ACCEPTED as a revision after the same semantic validation (status
# *_revised), unless ONS_STRICT_PINS=1. Every file actually kept is re-pinned
# (bytes, md5, sha256, served ETag) in downloads/<id>/observed_pins.tsv, which
# build.sh and verify.sh check the local files against.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ons_brazil_dados_hidrologicos_hourly_reservoir_outflow_m3s_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
VALIDATOR="$RECIPE_DIR/scripts/validate_download.py"
BASE="https://ons-aws-prod-opendata.s3.amazonaws.com"
CKAN_URL="https://dados.ons.org.br/api/3/action/package_show?id=dados_hidrologicos_ho"
UA="openzl-public-datasets-ons/1.0"
STRICT="${ONS_STRICT_PINS:-0}"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT strict_pins=$STRICT"

OBSERVED="$DOWNLOAD_DIR/observed_pins.tsv"
PREV="$DOWNLOAD_DIR/observed_pins.prev.tsv"
if [ -f "$OBSERVED" ]; then cp "$OBSERVED" "$PREV"; else : > "$PREV"; fi
printf 'kind\tmonth\tfile\tbytes\tmd5\tsha256\tetag\tstatus\tdetail\n' > "$OBSERVED.tmp"

field() { sed -n "s/.*\b$1=\([^ ]*\).*/\1/p" <<<"$2" | head -1; }
header_etag() { tr -d '\r' < "$1" | sed -n 's/^[Ee][Tt]ag: *"\{0,1\}\([^"]*\)"\{0,1\}$/\1/p' | tail -1; }

# 1. CKAN package_show: license must still be cc-by and every pinned month listed
curl -fsS --max-time 120 --retry 5 --retry-delay 5 --retry-all-errors --user-agent "$UA" \
  -o "$DOWNLOAD_DIR/package_show.json.part" "$CKAN_URL"
mv "$DOWNLOAD_DIR/package_show.json.part" "$DOWNLOAD_DIR/package_show.json"
ckan_line="$(python3 -I -B "$VALIDATOR" ckan --months-file "$SOURCES" "$DOWNLOAD_DIR/package_show.json")" || {
  echo "FATAL: CKAN package_show failed validation" >&2; exit 1; }
echo "ckan $ckan_line"

# fetch_one <kind> <month> <key> <pinned size> <pinned etag>
fetch_one() {
  local kind="$1" month="$2" key="$3" size="$4" etag="$5"
  local name out url status line got_size got_md5 got_sha served cur_etag vargs
  name="$(basename "$key")"
  out="$DOWNLOAD_DIR/$name"
  url="$BASE/$key"
  case "$kind" in
    parquet|csv) vargs=("$kind" --month "$month") ;;
    *) vargs=("$kind") ;;
  esac
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out" "$out.part" "$out.part.etag" "$out.headers"
  status=""
  served="$etag"
  if [ -s "$out" ]; then
    line="$(python3 -I -B "$VALIDATOR" "${vargs[@]}" "$out")" || { echo "cached $name invalid; refetching"; rm -f "$out"; line=""; }
    if [ -n "$line" ]; then
      got_size="$(field bytes "$line")"; got_md5="$(field md5 "$line")"; got_sha="$(field sha256 "$line")"
      if [ "$got_size" = "$size" ] && { [[ "$etag" == *-* ]] || [ "$got_md5" = "$etag" ]; }; then
        status="cache_hit"
      elif awk -F'\t' -v f="$name" -v s="$got_sha" '$3==f && $6==s {ok=1} END {exit !ok}' "$PREV"; then
        status="cache_hit_revised"
        served="$(awk -F'\t' -v f="$name" '$3==f {print $7}' "$PREV" | tail -1)"
      else
        echo "cached $name matches neither the pin nor the previous observed pin; refetching"
        rm -f "$out"
      fi
    fi
  fi
  if [ -z "$status" ]; then
    status="downloaded"
    cur_etag="$(curl -sSfIL --max-time 60 --retry 5 --retry-delay 5 --retry-all-errors --user-agent "$UA" "$url" \
      | tr -d '\r' | sed -n 's/^[Ee][Tt]ag: *"\{0,1\}\([^"]*\)"\{0,1\}$/\1/p' | tail -1)" || {
      echo "FATAL: $url is not reachable" >&2; exit 1; }
    # liveness: one-byte range GET
    curl -sSfL --max-time 60 --retry 5 --retry-delay 5 --retry-all-errors -r 0-0 -o /dev/null \
      --user-agent "$UA" "$url" || { echo "FATAL: range GET failed for $url" >&2; exit 1; }
    if [ -f "$out.part" ] && [ "$(cat "$out.part.etag" 2>/dev/null)" != "$cur_etag" ]; then
      echo "discarding stale partial $name.part (object changed upstream)"
      rm -f "$out.part"
    fi
    printf '%s' "$cur_etag" > "$out.part.etag"
    echo "[$(date -Is)] fetching $url (pinned $size bytes, etag $cur_etag)"
    curl -fL --no-progress-meter -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize 100000000 \
      --user-agent "$UA" --dump-header "$out.headers" --output "$out.part" "$url"
    served="$(header_etag "$out.headers")"
    [ -n "$served" ] || served="$cur_etag"
    if [ "$served" != "$cur_etag" ]; then
      rm -f "$out.part" "$out.part.etag" "$out.headers"
      echo "FATAL: $name changed upstream during the transfer ($cur_etag -> $served); re-run" >&2
      exit 1
    fi
    mv "$out.part" "$out"
    rm -f "$out.part.etag" "$out.headers"
    line="$(python3 -I -B "$VALIDATOR" "${vargs[@]}" "$out")" || {
      echo "FATAL: $name failed semantic validation; removing it" >&2; rm -f "$out"; exit 1; }
    got_size="$(field bytes "$line")"; got_md5="$(field md5 "$line")"; got_sha="$(field sha256 "$line")"
    if [[ "$served" != *-* ]] && [ "$got_md5" != "$served" ]; then
      echo "FATAL: $name md5 $got_md5 != served single-part ETag $served (corrupt transfer); removing it" >&2
      rm -f "$out"; exit 1
    fi
    if [ "$served" != "$etag" ] || [ "$got_size" != "$size" ]; then
      if [ "$STRICT" = "1" ]; then
        rm -f "$out"
        echo "FATAL: $name is $got_size bytes etag $served, pinned $size etag $etag (upstream revision); ONS_STRICT_PINS=1" >&2
        exit 1
      fi
      echo "WARNING: $name revised upstream: $got_size bytes etag $served (pinned $size etag $etag); accepted and re-pinned"
      status="downloaded_revised"
    fi
  fi
  echo "$status $kind $month $name $line"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$kind" "$month" "$name" "$got_size" "$got_md5" "$got_sha" \
    "$served" "$status" "$(sed 's/^bytes=[^ ]* md5=[^ ]* sha256=[^ ]* //' <<<"$line")" >> "$OBSERVED.tmp"
}

n=0
while IFS=$'\t' read -r kind month key size etag lastmod; do
  [ "$kind" = "kind" ] && continue
  [ -n "$kind" ] || continue
  fetch_one "$kind" "$month" "$key" "$size" "$etag" < /dev/null
  n=$((n + 1))
done < "$SOURCES"
if [ "$n" != "98" ]; then
  echo "FATAL: sources.tsv listed $n resources, expected 98 (94 parquet + 3 csv + 1 dictionary)" >&2
  exit 1
fi

mv "$OBSERVED.tmp" "$OBSERVED"
cp "$OBSERVED" "$LOG_DIR/observed_pins.$RUN_TS.tsv"
rm -f "$PREV"
revised="$(awk -F'\t' 'NR>1 && $8 ~ /revised/' "$OBSERVED" | wc -l)"
total="$(awk -F'\t' 'NR>1 {s+=$4} END {print s}' "$OBSERVED")"
echo "files=$n revised=$revised total_bytes=$total observed=$OBSERVED"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
