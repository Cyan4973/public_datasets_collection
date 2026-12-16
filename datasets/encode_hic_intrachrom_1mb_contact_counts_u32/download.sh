#!/usr/bin/env bash
# Range-fetch, for each of the pinned ENCODE Hi-C .hic v9 files in sources.tsv,
# only: the header, the master index (at the pinned footerPosition), the
# chr1-22/chrX intra-chromosomal matrix metadata records (2 KiB prefix,
# extended to the full record only if the 1 Mb entry lies further in), and
# the zlib blocks of the 1 Mb (binSize 1000000) resolution of those matrices.
# Whole .hic files (11 - 86 GB, 4.3 TB for the pinned set) are never fetched.
# Requests are batched per file and per stage in one curl invocation (curl -K
# config with `next` separators) so connections are reused.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="encode_hic_intrachrom_1mb_contact_counts_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HIC="$RECIPE_DIR/scripts/hic.py"
SOURCES="$RECIPE_DIR/sources.tsv"
EXPECTED_FILES=94
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$HIC" selftest

# ---------------------------------------------------------------- license --
POLICY="$DOWNLOAD_DIR/citing-encode.json"
curl --globoff -fsS --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
  -A "$UA" -H 'Accept: application/json' -o "$POLICY.part" \
  'https://www.encodeproject.org/help/citing-encode/?format=json'
mv "$POLICY.part" "$POLICY"
grep -q 'External data users may freely download, analyze and publish results based on any ENCODE data without restrictions' "$POLICY" || {
  echo "FATAL: ENCODE data-use policy sentence not found in $POLICY" >&2
  exit 1
}
echo "license ok: ENCODE Data Use Policy for External Users sentence present"

# ----------------------------------------------------------- batch fetch --
# fetch_batch URL TOTAL PLAN: PLAN lines are "FIRST LAST PATH". Every part must
# come back as HTTP 206 with Content-Range "bytes FIRST-LAST/TOTAL" (TOTAL =
# pinned ENCODE file_size, the whole-file identity check available for a
# partial fetch) and exactly LAST-FIRST+1 bytes. Parts already present with
# the planned size are kept (resume). Adds fetched bytes to BATCH_BYTES.
BATCH_BYTES=0
fetch_batch() {
  local url="$1" total="$2" plan="$3" cfg="$3.curlcfg"
  local attempt first last out want pending code cr
  for attempt in 1 2 3 4 5 6; do
    : > "$cfg"
    pending=0
    while read -r first last out; do
      want=$((last - first + 1))
      if [[ -s "$out" && "$(stat -c %s "$out")" == "$want" ]]; then continue; fi
      rm -f "$out" "$out.part" "$out.hdr"
      mkdir -p "$(dirname "$out")"
      (( pending == 0 )) || echo "next" >> "$cfg"
      printf 'url = "%s"\nrange = "%s-%s"\noutput = "%s.part"\ndump-header = "%s.hdr"\n' \
        "$url" "$first" "$last" "$out" "$out" >> "$cfg"
      printf 'fail\nsilent\nshow-error\ngloboff\nretry = 5\nretry-delay = 5\nretry-all-errors\nconnect-timeout = 60\nspeed-limit = 1024\nspeed-time = 120\nmax-filesize = %s\nuser-agent = "%s"\n' \
        $((want + 1024)) "$UA" >> "$cfg"
      pending=$((pending + 1))
    done < "$plan"
    (( pending > 0 )) || return 0
    curl -K "$cfg" || echo "curl batch exit=$? attempt=$attempt pending=$pending" >&2
    pending=0
    while read -r first last out; do
      want=$((last - first + 1))
      if [[ -s "$out" && "$(stat -c %s "$out")" == "$want" ]]; then continue; fi
      code="$(tr -d '\r' < "$out.hdr" 2>/dev/null | awk '/^HTTP\//{c=$2} END{print c}')"
      cr="$(tr -d '\r' < "$out.hdr" 2>/dev/null | awk 'tolower($1)=="content-range:"{print $2" "$3}' | tail -n 1)"
      if [[ "$code" == "206" && "$cr" == "bytes $first-$last/$total" \
            && -f "$out.part" && "$(stat -c %s "$out.part")" == "$want" ]]; then
        mv "$out.part" "$out"
        rm -f "$out.hdr"
        BATCH_BYTES=$((BATCH_BYTES + want))
      else
        echo "retry attempt=$attempt http=$code content_range='$cr' part=${out#"$DATA_ROOT"/}" >&2
        rm -f "$out.part"
        pending=$((pending + 1))
      fi
    done < "$plan"
    (( pending > 0 )) || return 0
    sleep $((attempt * 15))
  done
  echo "FATAL: batch $plan still has missing parts after retries" >&2
  exit 1
}

# ------------------------------------------------------------ per file --
SUMMARY="$DOWNLOAD_DIR/download_summary.tsv"
printf 'accession\tbiosample_term_name\tfile_size\tfetched_bytes\tstored_bytes\n' > "$SUMMARY.part"
n_files=0
grand=0
while IFS=$'\t' read -r acc exp term cls assay analysis size md5 url version footer reads chr1sum software; do
  [[ "$acc" != "accession" ]] || continue
  [[ "$acc" =~ ^ENCFF[0-9A-Z]{6}$ ]] || { echo "bad accession $acc" >&2; exit 1; }
  [[ "$url" == https://encode-public.s3.amazonaws.com/*/"$acc".hic ]] || { echo "bad url $url" >&2; exit 1; }
  [[ "$version" == 9 ]] || { echo "FATAL: $acc pinned version $version != 9" >&2; exit 1; }
  [[ "$size" =~ ^[0-9]+$ && "$footer" =~ ^[0-9]+$ && "$chr1sum" =~ ^[0-9]+$ ]] || { echo "bad pins for $acc" >&2; exit 1; }
  d="$DOWNLOAD_DIR/$acc"
  mkdir -p "$d/meta" "$d/blocks"
  BATCH_BYTES=0
  echo "file $acc biosample='$term' assay='$assay' size=$size footer=$footer chr1_sum_1mb=$chr1sum"

  # header: first 32 KiB; extend to 256 KiB if the attribute strings run longer
  echo "0 32767 $d/head.bin" > "$d/head.plan"
  fetch_batch "$url" "$size" "$d/head.plan"
  st="$(python3 -I "$HIC" head-check "$d/head.bin" "$footer")"
  if [[ "$st" == more ]]; then
    echo "0 262143 $d/head.bin" > "$d/head.plan"
    fetch_batch "$url" "$size" "$d/head.plan"
    st="$(python3 -I "$HIC" head-check "$d/head.bin" "$footer")"
  fi
  [[ "$st" == ok ]] || { echo "FATAL: $acc header check: $st" >&2; exit 1; }

  # master index at the pinned footerPosition (326 entries ~ 5.6 KiB)
  last=$((footer + 16383)); (( last < size )) || last=$((size - 1))
  echo "$footer $last $d/master.bin" > "$d/master.plan"
  fetch_batch "$url" "$size" "$d/master.plan"
  st="$(python3 -I "$HIC" master-check "$d/head.bin" "$d/master.bin")"
  if [[ "$st" == more ]]; then
    last=$((footer + 1048575)); (( last < size )) || last=$((size - 1))
    echo "$footer $last $d/master.bin" > "$d/master.plan"
    fetch_batch "$url" "$size" "$d/master.plan"
    st="$(python3 -I "$HIC" master-check "$d/head.bin" "$d/master.bin")"
  fi
  [[ "$st" == ok ]] || { echo "FATAL: $acc master index check: $st" >&2; exit 1; }

  # per-chromosome matrix metadata (prefix, then full record where needed)
  for pass in 1 2; do
    python3 -I "$HIC" meta-plan "$d/head.bin" "$d/master.bin" "$d/meta" "$size" > "$d/meta.plan"
    fetch_batch "$url" "$size" "$d/meta.plan"
  done

  # 1 Mb blocks of every chromosome (chr1 sumCounts must equal the pin)
  python3 -I "$HIC" block-plan "$d/head.bin" "$d/meta" "$d/blocks" "$chr1sum" "$size" > "$d/blocks.plan"
  fetch_batch "$url" "$size" "$d/blocks.plan"
  python3 -I "$HIC" check-file "$d/head.bin" "$d/meta" "$d/blocks"

  stored="$(du -sb "$d" | cut -f1)"
  printf '%s\t%s\t%s\t%s\t%s\n' "$acc" "$term" "$size" "$BATCH_BYTES" "$stored" >> "$SUMMARY.part"
  echo "done $acc fetched_bytes=$BATCH_BYTES stored_bytes=$stored"
  grand=$((grand + BATCH_BYTES))
  n_files=$((n_files + 1))
done < "$SOURCES"
mv "$SUMMARY.part" "$SUMMARY"

[[ "$n_files" == "$EXPECTED_FILES" ]] || { echo "FATAL: expected $EXPECTED_FILES files, got $n_files" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n_files fetched_bytes_this_run=$grand stored_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
