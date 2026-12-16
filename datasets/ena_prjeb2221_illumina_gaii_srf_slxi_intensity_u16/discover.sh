#!/usr/bin/env bash
# Documentation of how tiles.tsv was resolved (2026-12-16). Not part of the
# download/build path; re-running it issues ~10-60 small ftp:// range
# requests per file (SRF index footer, DBH position table, 64-byte DBH heads)
# and writes a candidate tiles.tsv to $OUT (default /tmp/<id>_discover).
#
#   bash discover.sh            # lane 2 (5237_2#0..8), 60 MB per-file budget
#
# Selection rule: ENA PRJEB2221 SRF runs whose submitted file is a lane-2 tag
# file of Sanger run 5237 (5237_2#<tag>.srf, 9 files); from each, the leading
# whole tiles whose cumulative prefix end is <= 60,000,000 bytes (at least
# one tile). Tagged files have 22-34 MB tiles (1-2 kept); the tag-0 file
# (unrecognised tags) has ~4 MB tiles (14 kept). Lane 3 (8 files, 33-52 MB per leading tile in 6 of them) is
# deliberately left out to keep the primary output near 0.5 GB.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${OUT:-/tmp/ena_prjeb2221_illumina_gaii_srf_slxi_intensity_u16_discover}"
BUDGET="${BUDGET:-60000000}"
mkdir -p "$OUT/rows"
curl --fail --silent --show-error --max-time 300 -o "$OUT/filereport.tsv" \
  "https://www.ebi.ac.uk/ena/portal/api/filereport?accession=PRJEB2221&result=read_run&fields=run_accession,instrument_model,library_layout,submitted_format,submitted_bytes,submitted_md5,submitted_ftp&format=tsv"
awk -F'\t' '$4=="SRF" && $7 ~ /\/5237_2%23|\/5237_2#/' "$OUT/filereport.tsv" | sort > "$OUT/lane2.tsv"
split -l 1 -d "$OUT/lane2.tsv" "$OUT/rows/r"
ls "$OUT"/rows/r?? | xargs -P 9 -I{} sh -c \
  "python3 -I '$RECIPE_DIR/scripts/discover_tiles.py' {} '$BUDGET' 20 > {}.out 2> {}.err"
{
  echo "# run	submitted_file	file_bytes	submitted_md5	ftp_url	lane	prefix_end	tiles(tile:start:end)	n_dbh_total"
  cat "$OUT"/rows/r??.out | sort
} > "$OUT/tiles.tsv"
cat "$OUT/tiles.tsv"
