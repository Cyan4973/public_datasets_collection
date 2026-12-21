#!/usr/bin/env bash
# Authoring-time discovery (not part of download/build): list the polar LDEC
# maps, fetch every PDS3 label (~3.8 KB each) and print bits, size, pixel
# scale and label maximum, so the selection in sources.tsv can be re-derived.
# Optional: VOLUME_MD5=1 also fetches the 48 MB volume MD5 list and prints the
# MD5s of the selected products.
# Usage: bash discover.sh [work_dir]   (default /tmp/autocollect/<id>/discover)
set -euo pipefail
DATASET_ID="nasa_pds_lro_lola_gdr_polar_shot_count_u8"
WORK="${1:-/tmp/autocollect/$DATASET_ID/discover}"
mkdir -p "$WORK"
VOL="https://pds-geosciences.wustl.edu/lro/lro-l-lola-3-rdr-v1/lrolol_1xxx"
DIR="$VOL/data/lola_gdr/polar/img"
CURL=(curl -fsSL --retry 3 --max-time 120)

"${CURL[@]}" "$DIR/" -o "$WORK/listing.html"
mapfile -t products < <(grep -oiE 'ldec_[0-9]+[ns]_[0-9]+m\.img' "$WORK/listing.html" | tr 'A-Z' 'a-z' | sed 's/\.img$//' | sort -u)
echo "products: ${#products[@]}"
printf 'product\tbits\tlines\timg_bytes\tscale_m\tlabel_max\tcreated\n'
for p in "${products[@]}"; do
  [[ -s "$WORK/$p.lbl" ]] || "${CURL[@]}" "$DIR/$p.lbl" -o "$WORK/$p.lbl"
  f() { grep -m1 -E "^\s*$1\s*=" "$WORK/$p.lbl" | sed -E 's/^[^=]*=\s*//; s/\s*<.*//; s/"//g; s/\s+$//'; }
  lines="$(f LINES)"; samples="$(f LINE_SAMPLES)"; bits="$(f SAMPLE_BITS)"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$p" "$bits" "$lines" $((lines * samples * bits / 8)) \
    "$(f MAP_SCALE)" "$(f MAXIMUM)" "$(f PRODUCT_CREATION_TIME)"
done
echo
echo "Selection (see README 'Selection'): bits == 8, 20 <= scale_m <= 120, img_bytes < 900e6, and at most"
echo "one map per (pole, scale_m), because same-pole same-scale maps are byte crops of each other."
if [[ "${VOLUME_MD5:-0}" == "1" ]]; then
  md5name="$("${CURL[@]}" "$VOL/../" | grep -oE 'lrolol_1xxx_[0-9]{6}\.md5' | sort -u | tail -1)"
  [[ -s "$WORK/$md5name" ]] || "${CURL[@]}" "$VOL/../$md5name" -o "$WORK/$md5name"
  grep -iE 'polar\\img\\ldec_(75n_120m|80n_80m|85n_40m|875n_20m|75s_60m|80s_40m|875s_20m)\.(img|lbl)' "$WORK/$md5name"
fi
