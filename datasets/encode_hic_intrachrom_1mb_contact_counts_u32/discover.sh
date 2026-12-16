#!/usr/bin/env bash
# Documents how sources.tsv was resolved. Not part of the acceptance path:
# download.sh reads the frozen sources.tsv and never re-runs the search.
#
# 1. ENCODE search JSON (all released GRCh38 'contact matrix' .hic files from
#    the ENCODE Processing Pipeline), explicit re-filtering and one deepest
#    (largest file_size) file per biosample  -> candidates.tsv
# 2. Per candidate, three small range GETs: header (first 32 KiB, extended if
#    the attributes run longer), master index (16 KiB at footerPosition) and
#    the first 4 KiB of the chr1-chr1 matrix metadata (holds the 1 Mb
#    resolution record and its sumCounts).
# 3. Reject version != 9; keep chr1 1 Mb sumCounts >= MIN_CHR1_SUM -> sources.tsv
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${1:-/tmp/autocollect/encode_hic_intrachrom_1mb_contact_counts_u32/discover}"
MIN_CHR1_SUM="${MIN_CHR1_SUM:-50000000}"
SEL="$RECIPE_DIR/scripts/select_files.py"
mkdir -p "$OUT_DIR/probe"

Q='https://www.encodeproject.org/search/?type=File&file_format=hic&output_type=contact+matrix'
Q+='&lab.title=ENCODE+Processing+Pipeline&assembly=GRCh38&status=released&format=json&limit=all'
for f in accession file_size md5sum dataset cloud_metadata biosample_ontology.term_name \
         biosample_ontology.classification output_type assay_term_name assay_title assembly \
         lab.title status file_format submitted_file_name analyses.title no_file_available; do
  Q+="&field=$f"
done
[[ -s "$OUT_DIR/search.json" ]] || curl -fsS --max-time 300 -H 'Accept: application/json' -o "$OUT_DIR/search.json" "$Q"
python3 -I "$SEL" candidates "$OUT_DIR/search.json" "$OUT_DIR/candidates.tsv"

get() { # url first last out
  [[ -s "$4" ]] && return 0
  curl --globoff -fsS --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
    -r "$2-$3" -o "$4.part" "$1"
  mv "$4.part" "$4"
}
while IFS=$'\t' read -r acc _exp _term _cls _assay _an size _md5 url; do
  [[ "$acc" != accession ]] || continue
  d="$OUT_DIR/probe/$acc"; mkdir -p "$d"
  get "$url" 0 32767 "$d/head.bin"
  st="$(python3 -I "$SEL" probe-head "$d/head.bin")"
  if [[ "$st" == more ]]; then
    rm -f "$d/head.bin"; get "$url" 0 262143 "$d/head.bin"
    st="$(python3 -I "$SEL" probe-head "$d/head.bin")"
  fi
  read -r fpos c1 <<<"$st"
  get "$url" "$fpos" $((fpos + 16383)) "$d/master.bin"
  mpos="$(python3 -I "$SEL" probe-master "$d/master.bin" "$c1")"
  get "$url" "$mpos" $((mpos + 4095)) "$d/chr1_meta.bin"
  echo "probed $acc size=$size footer=$fpos chr1_meta=$mpos"
done < "$OUT_DIR/candidates.tsv"

python3 -I "$SEL" finalize "$OUT_DIR/candidates.tsv" "$OUT_DIR/probe" "$MIN_CHR1_SUM" "$OUT_DIR/sources.tsv"
echo "wrote $OUT_DIR/sources.tsv (copy to $RECIPE_DIR/sources.tsv to freeze)"
