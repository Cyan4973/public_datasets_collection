#!/usr/bin/env bash
# Download the 10 SuiteSparse LAW web-crawl Matrix Market tarballs (pinned in scripts/law_mm.py):
#   - cnr-2000, in-2004, eu-2005 whole (94,146,895 bytes), checked against the R2 ETag;
#   - the leading bytes only of webbase-2001, uk-2002, indochina-2004, it-2004, arabic-2005, sk-2005 and
#     uk-2005 (315,621,376 bytes in total, 39-46 MiB each), fetched as 8 MiB HTTP range requests that
#     are appended one by one (resumable at chunk granularity). Every chunk response must be
#     206 with Content-Range "bytes a-b/<pinned object size>" and the pinned ETag, so all chunks come
#     from the same pinned object.
# Plus the SuiteSparse about page and the LAW group page (license evidence). Every payload is then
# validated by `law_mm.py check-download` (size, ETag or prefix provenance, tar member name and size,
# Matrix Market banner, name/id/kind headers, size line, first entry lines).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="suitesparse_law_web_crawl_hyperlink_row_index_u32"
BASE_URL="${SUITESPARSE_R2_MM_LAW:-https://pub-1f9bd583e51348959c3322c3e515483d.r2.dev/MM/LAW}"
SITE_URL="https://sparse.tamu.edu"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-suitesparse-law/1.0"
TOOL="$RECIPE_DIR/scripts/law_mm.py"
CHUNK=$((8 * 1024 * 1024))
EXPECTED_COUNT=10
EXPECTED_TOTAL=409768271

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL"

python3 -I "$TOOL" selftest

fetch_small() {  # url output max_bytes
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --max-time 120 --max-filesize "$3" --user-agent "$UA" \
    --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# License evidence 1: the SuiteSparse about page states the matrices are CC-BY 4.0.
fetch_small "$SITE_URL/about" "$DOWNLOAD_DIR/about.html" 2000000
if ! tr -s '[:space:]' ' ' < "$DOWNLOAD_DIR/about.html" \
    | grep -Eiq 'matrices themselves are under the CC-BY 4\.0 Licen[cs]e'; then
  echo "FATAL: about page no longer states the CC-BY 4.0 grant for the matrices" >&2
  exit 1
fi
echo "license_ok CC-BY-4.0 source=$SITE_URL/about"

mapfile -t ENTRIES < <(python3 -I "$TOOL" list)
if [ "${#ENTRIES[@]}" != "$EXPECTED_COUNT" ]; then echo "FATAL: expected $EXPECTED_COUNT pinned graphs" >&2; exit 1; fi

# License evidence 2: the LAW group page lists every pinned tarball, asks only for citation, and has
# no group-level restriction (contrast: the blocked Schenk_* groups carry a research-only clause).
page="$DOWNLOAD_DIR/LAW_group.html"
fetch_small "$SITE_URL/LAW?per_page=All" "$page" 5000000
text="$(tr -s '[:space:]' ' ' < "$page")"
if grep -Eiq 'research purposes|non-?commercial|not be redistributed|all rights reserved|University of Basel' <<<"$text"; then
  echo "FATAL: LAW group page now carries restrictive terms; re-check rights" >&2
  exit 1
fi
for entry in "${ENTRIES[@]}"; do
  read -r name _mode _file _bytes _total _etag <<<"$entry"
  if ! grep -Fq "MM/LAW/$name.tar.gz" "$page"; then
    echo "FATAL: LAW group page no longer lists MM/LAW/$name.tar.gz" >&2
    exit 1
  fi
done
echo "group_page_ok LAW"

header_value() {  # header-file name -> value of the last occurrence (case-insensitive), CR stripped
  tr -d '\r' < "$1" | awk -v k="$(tr '[:upper:]' '[:lower:]' <<<"$2")" -F': ' \
    'tolower($1)==k {v=substr($0, length($1)+3)} END {print v}'
}

fetch_whole() {  # name file bytes
  local name="$1" file="$2" bytes="$3" out="$DOWNLOAD_DIR/$2"
  if [ -f "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$bytes" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cached $file"
    return
  fi
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$out.part"; fi
  rm -f "$out"
  echo "downloading $name whole expected_bytes=$bytes"
  curl --fail --location --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --silent --show-error --user-agent "$UA" \
    --output "$out.part" "$BASE_URL/$name.tar.gz" < /dev/null
  local got
  got="$(wc -c < "$out.part" | tr -d ' ')"
  if [ "$got" != "$bytes" ]; then
    echo "FATAL: $name.tar.gz size $got != pinned $bytes (partial kept for resume if smaller)" >&2
    if [ "$got" -gt "$bytes" ]; then rm -f "$out.part"; fi
    exit 1
  fi
  mv "$out.part" "$out"
}

fetch_prefix() {  # name file bytes total etag
  local name="$1" file="$2" bytes="$3" total="$4" etag="$5" out="$DOWNLOAD_DIR/$2"
  local prov="$DOWNLOAD_DIR/$name.prefix.provenance"
  if [ -f "$out" ] && [ -f "$prov" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$bytes" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cached $file"
    return
  fi
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$out.part"; fi
  rm -f "$out" "$prov"
  touch "$out.part"
  local have end hdr chunk status crange getag want_len got_len
  hdr="$DOWNLOAD_DIR/.$name.hdr"
  chunk="$DOWNLOAD_DIR/.$name.chunk"
  echo "downloading $name prefix bytes=$bytes of $total"
  while :; do
    have="$(wc -c < "$out.part" | tr -d ' ')"
    if [ "$have" -ge "$bytes" ]; then break; fi
    end=$((have + CHUNK))
    if [ "$end" -gt "$bytes" ]; then end="$bytes"; fi
    end=$((end - 1))
    rm -f "$hdr" "$chunk"
    curl --fail --location --range "$have-$end" \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --silent --show-error --user-agent "$UA" \
      --dump-header "$hdr" --output "$chunk" "$BASE_URL/$name.tar.gz" < /dev/null
    status="$(tr -d '\r' < "$hdr" | awk '/^HTTP\// {s=$2} END {print s}')"
    crange="$(header_value "$hdr" content-range)"
    getag="$(header_value "$hdr" etag)"
    want_len=$((end - have + 1))
    got_len="$(wc -c < "$chunk" | tr -d ' ')"
    if [ "$status" != "206" ] || [ "$crange" != "bytes $have-$end/$total" ] \
        || [ "$getag" != "\"$etag\"" ] || [ "$got_len" != "$want_len" ]; then
      echo "FATAL: $name range $have-$end: status=$status content-range='$crange' etag=$getag bytes=$got_len" \
        "(want 206, 'bytes $have-$end/$total', \"$etag\", $want_len); the object changed or the range failed" >&2
      rm -f "$chunk"
      exit 1
    fi
    cat "$chunk" >> "$out.part"
    rm -f "$chunk" "$hdr"
  done
  if [ "$(wc -c < "$out.part" | tr -d ' ')" != "$bytes" ]; then
    echo "FATAL: $name prefix overshoot" >&2; rm -f "$out.part"; exit 1
  fi
  mv "$out.part" "$out"
  printf '%s\t%s\t%s\t%s\n' "$name" "$etag" "$total" "$bytes" > "$prov"
}

FILES=()
for entry in "${ENTRIES[@]}"; do
  read -r name mode file bytes total etag <<<"$entry"
  FILES+=("$file")
  if [ "$mode" = "whole" ]; then
    fetch_whole "$name" "$file" "$bytes"
  else
    fetch_prefix "$name" "$file" "$bytes" "$total" "$etag"
  fi
done

# Prefix provenance (pinned ETag / object size / bytes fetched) for check-download and build.
cat "$DOWNLOAD_DIR"/*.prefix.provenance | sort > "$DOWNLOAD_DIR/prefix_provenance.tsv"

for entry in "${ENTRIES[@]}"; do
  read -r name _rest <<<"$entry"
  if ! python3 -I "$TOOL" check-download --downloads "$DOWNLOAD_DIR" --name "$name"; then
    echo "FATAL: $name failed payload validation; removing it" >&2
    rm -f "$DOWNLOAD_DIR/$(python3 -I "$TOOL" list | awk -v n="$name" '$1==n {print $3}')" \
      "$DOWNLOAD_DIR/$name.prefix.provenance"
    exit 1
  fi
done

( cd "$DOWNLOAD_DIR" && sha256sum "${FILES[@]}" > SHA256SUMS.observed )
total="$(cd "$DOWNLOAD_DIR" && cat "${FILES[@]}" | wc -c | tr -d ' ')"
if [ "$total" != "$EXPECTED_TOTAL" ]; then
  echo "FATAL: total payload bytes $total != pinned $EXPECTED_TOTAL" >&2
  exit 1
fi
echo "download_ok files=${#FILES[@]} bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
