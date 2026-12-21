#!/usr/bin/env bash
# Range-fetch the chr22 full-resolution data of 217 pinned ENCODE total RNA-seq
# "plus strand signal of unique reads" bigWigs (plus each file's header/chrom
# tree and R-tree index).  Whole files (21 MB - 737 MB each, 34.5 GB total)
# are never downloaded; about 1.5% of that is fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="encode_total_rnaseq_star_unique_plus_signal_rpm_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BW="$RECIPE_DIR/scripts/bigwig.py"
CHROMS="chr22"
EXPECTED_FILES=217
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID chroms=$CHROMS"

python3 -I "$BW" selftest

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

# ------------------------------------------------------------ range fetch --
# fetch_range URL FIRST LAST OUT TOTAL: exact byte range, every response must
# be HTTP 206 with Content-Range "bytes A-LAST/TOTAL" for the requested A; the
# pinned whole-file size TOTAL is the only whole-file identity check available
# for a partial fetch.  Resumable: a partial OUT.part is extended from its
# current length (curl -C cannot be combined with -r, so the resume offset is
# folded into the range).  Stall-based abort (--speed-limit/--speed-time), no
# hard --max-time.
fetch_range() {
  local url="$1" first="$2" last="$3" out="$4" total="$5"
  local want=$((last - first + 1))
  if [[ -s "$out" && "$(stat -c %s "$out")" == "$want" ]]; then
    echo "cache_hit bytes=$want file=${out#"$DATA_ROOT"/}"
    return 0
  fi
  rm -f "$out"
  local attempt code cr have a
  for attempt in 1 2 3 4 5 6 7 8; do
    have=0
    [[ -f "$out.part" ]] && have="$(stat -c %s "$out.part")"
    if (( have > want )); then rm -f "$out.part"; have=0; fi
    if (( have < want )); then
      a=$((first + have))
      rm -f "$out.seg" "$out.hdr"
      code="$(curl --globoff -fsS --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        --max-filesize $((want - have + 1024)) -A "$UA" -r "$a-$last" \
        -D "$out.hdr" -o "$out.seg" -w '%{http_code}' "$url" || true)"
      cr="$(tr -d '\r' < "$out.hdr" 2>/dev/null | awk 'tolower($1)=="content-range:"{print $2" "$3}' | tail -n 1)"
      # A stalled 206 transfer leaves a valid prefix of [a, last] in .seg; it
      # is appended and the next attempt resumes after it.
      if [[ "$code" == "206" && "$cr" == "bytes $a-$last/$total" && -f "$out.seg" ]]; then
        cat "$out.seg" >> "$out.part"
      else
        echo "retry attempt=$attempt http=$code content_range='$cr' have=$have file=${out#"$DATA_ROOT"/}" >&2
        rm -f "$out.seg" "$out.hdr"
        sleep $((attempt * 10))
        continue
      fi
      rm -f "$out.seg" "$out.hdr"
      have="$(stat -c %s "$out.part")"
    fi
    if (( have == want )); then
      mv "$out.part" "$out"
      echo "fetched bytes=$want range=$first-$last file=${out#"$DATA_ROOT"/}"
      return 0
    fi
    echo "partial attempt=$attempt have=$have want=$want file=${out#"$DATA_ROOT"/}" >&2
    sleep $((attempt * 5))
  done
  echo "FATAL: range fetch failed for $url $first-$last" >&2
  exit 1
}

PLAN="$DOWNLOAD_DIR/download_plan.tsv"
printf 'accession\tpart\tfirst\tlast\tbytes\tsha256\n' > "$PLAN.part"
n_files=0
total_bytes=0
while IFS=$'\t' read -r acc exp term cls brep analysis size md5 url; do
  [[ "$acc" != "accession" ]] || continue
  [[ "$acc" =~ ^ENCFF[0-9A-Z]{6}$ ]] || { echo "bad accession $acc" >&2; exit 1; }
  [[ "$url" == https://encode-public.s3.amazonaws.com/*/"$acc".bigWig ]] || { echo "bad url $url" >&2; exit 1; }
  dir="$DOWNLOAD_DIR/$acc"
  mkdir -p "$dir"
  echo "file $acc experiment=$exp biosample='$term' size=$size"

  # header + zoom headers + chrom B+ tree + u64 data count
  if [[ -s "$dir/head.bin" ]] \
     && [[ "$(python3 -I "$BW" head-need "$dir/head.bin" 2>/dev/null || true)" == "$(stat -c %s "$dir/head.bin")" ]]; then
    need="$(stat -c %s "$dir/head.bin")"
    echo "cache_hit bytes=$need file=${dir#"$DATA_ROOT"/}/head.bin"
  else
    fetch_range "$url" 0 65535 "$dir/head.probe" "$size"
    need="$(python3 -I "$BW" head-need "$dir/head.probe")"
    if (( need <= 65536 )); then
      head -c "$need" "$dir/head.probe" > "$dir/head.bin.part"
      mv "$dir/head.bin.part" "$dir/head.bin"
    else
      fetch_range "$url" 0 $((need - 1)) "$dir/head.bin" "$size"
    fi
    rm -f "$dir/head.probe"
  fi

  # complete full-resolution R-tree index
  # (range bounded by header offsets: fullIndexOffset .. first zoom dataOffset,
  # so deeper libraries with bigger indexes are sized correctly)
  ir="$(python3 -I "$BW" index-range "$dir/head.bin" "$size")"
  read -r i0 i1 <<< "$ir"
  [[ "$i0" =~ ^[0-9]+$ && "$i1" =~ ^[0-9]+$ ]] || { echo "FATAL: bad index range '$ir' for $acc" >&2; exit 1; }
  fetch_range "$url" "$i0" "$i1" "$dir/index.bin" "$size"

  # contiguous per-chromosome block spans (plan verifies block tiling,
  # single-chrom blocks, and consecutive genomic order; check-span inflates
  # every chr22 block, requires type-1 bedGraph sections with monotone,
  # non-overlapping intervals, and fits the per-file RPM lattice)
  python3 -I "$BW" plan "$dir/head.bin" "$dir/index.bin" "$CHROMS" > "$dir/spans.tsv.part"
  [[ "$(wc -l < "$dir/spans.tsv.part")" == 1 ]] || { echo "FATAL: no chr22 span plan for $acc" >&2; exit 1; }
  mv "$dir/spans.tsv.part" "$dir/spans.tsv"
  printf '%s\thead\t0\t%s\t%s\t%s\n' "$acc" $((need - 1)) "$need" "$(sha256sum "$dir/head.bin" | cut -d' ' -f1)" >> "$PLAN.part"
  printf '%s\tindex\t%s\t%s\t%s\t%s\n' "$acc" "$i0" "$i1" $((i1 - i0 + 1)) "$(sha256sum "$dir/index.bin" | cut -d' ' -f1)" >> "$PLAN.part"
  total_bytes=$((total_bytes + need + i1 - i0 + 1))
  while IFS=$'\t' read -r chrom cid csize s0 s1 nblk; do
    fetch_range "$url" "$s0" "$s1" "$dir/$chrom.bin" "$size"
    python3 -I "$BW" check-span "$dir/head.bin" "$dir/index.bin" "$chrom" "$dir/$chrom.bin"
    printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$acc" "$chrom" "$s0" "$s1" $((s1 - s0 + 1)) "$(sha256sum "$dir/$chrom.bin" | cut -d' ' -f1)" >> "$PLAN.part"
    total_bytes=$((total_bytes + s1 - s0 + 1))
  done < "$dir/spans.tsv"
  n_files=$((n_files + 1))
done < "$RECIPE_DIR/sources.tsv"
mv "$PLAN.part" "$PLAN"

[[ "$n_files" == "$EXPECTED_FILES" ]] || { echo "FATAL: expected $EXPECTED_FILES files, got $n_files" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n_files bytes=$total_bytes"
