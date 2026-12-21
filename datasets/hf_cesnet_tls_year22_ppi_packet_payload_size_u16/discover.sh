#!/usr/bin/env bash
# Discovery helper (run once by the recipe author; NOT part of download/build/verify).
# Resolves the pinned day selection and writes days.tsv:
#   1. HF tree API at the pinned dataset revision -> 357 day files with size + LFS sha256
#   2. selection: every 18th day file in sorted order starting at the 10th (D20220110) -> 20 days
#   3. for each selected day: 8-byte trailer + footer range GETs (about 22 KB per day), then the
#      footer's sha256, row count, row-group count, ppi_size leaf count and projected chunk bytes.
# Usage: bash discover.sh [WORK_DIR]   (default /tmp/autocollect/<id>/discover)
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="hf_cesnet_tls_year22_ppi_packet_payload_size_u16"
REV="bc3e2a48158d481837c9a9427c2de8f747001e7a"
REPO="Lystea/CESNET-TLS-YEAR22-PARQUET"
WORK="${1:-/tmp/autocollect/$DATASET_ID/discover}"
PY=(python3 -I -B "$RECIPE_DIR/scripts/cesnet_ppi.py")
mkdir -p "$WORK"
curl -fsS --max-time 120 "https://huggingface.co/api/datasets/$REPO/tree/$REV?recursive=true" -o "$WORK/tree.json"
"${PY[@]}" select "$WORK/tree.json" > "$WORK/selected.tsv"
out="$WORK/days.tsv"
printf '#day\tfile\tsize\tlfs_sha256\tfooter_len\tfooter_sha256\trows\trow_groups\tppi_values\tppi_chunk_bytes\tlen_chunk_bytes\n' > "$out"
while IFS=$'\t' read -r day file size lfs; do
  url="https://huggingface.co/datasets/$REPO/resolve/$REV/$file"
  d="$WORK/$day"; mkdir -p "$d"
  curl -fsSL --max-time 120 -r "$((size - 8))-$((size - 1))" -o "$d/tail8.bin" "$url"
  flen=$(( $("${PY[@]}" footer-len "$d/tail8.bin") + 8 ))
  curl -fsSL --max-time 120 -r "$((size - flen))-$((size - 1))" -o "$d/footer.bin" "$url"
  [ "$(stat -c %s "$d/footer.bin")" = "$flen" ] || { echo "short footer $day" >&2; exit 1; }
  fsha="$(sha256sum "$d/footer.bin" | cut -d' ' -f1)"
  info="$("${PY[@]}" footer-info "$d/footer.bin" "$size")"
  IFS=$'\t' read -r rows rgs nvals ppib lenb <<<"$info"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$day" "$file" "$size" "$lfs" "$flen" "$fsha" \
    "$rows" "$rgs" "$nvals" "$ppib" "$lenb" >> "$out"
  echo "$day rows=$rows rgs=$rgs values=$nvals chunk_bytes=$((ppib + lenb))"
done < "$WORK/selected.tsv"
echo "wrote $out"
