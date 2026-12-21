#!/usr/bin/env bash
# Resolve sources.tsv for the Juno FGM perijove 1-s planetocentric recipe.
#
# Documentation of how the pinned product list was produced (run 2026-12-20);
# download.sh does NOT call this script. It:
#   1. fetches INDEX/INDEX.TAB of JNO-J-3-FGM-CAL-V1.0 (grows with every
#      delivery, so it is not pinned by download.sh),
#   2. keeps rows with STANDARD_DATA_PRODUCT_ID = "PC 1 SECOND" whose
#      FILE_SPECIFICATION_NAME matches DATA/JUPITER/PC/PERI-NN/*_pjNN_r1s_vVV.lbl
#      (the 1-second perijove-window subsets; the ~64 Hz full-rate *_pjNN_vVV
#      files and the daily *_r1s files are excluded),
#   3. fetches each label, checks its MD5 against PRODUCT_LABEL_MD5CHECKSUM,
#      reads MD5_CHECKSUM, ^TABLE offset and ROWS from it, and HEADs the .sts
#      for its Content-Length,
#   4. writes sources.tsv (one row per product) to the path given as $1.
set -euo pipefail

OUT="${1:?usage: discover.sh <output sources.tsv>}"
BASE="https://pds-ppi.igpp.ucla.edu/data/JNO-J-3-FGM-CAL-V1.0"
UA="openzl-public-datasets-juno-fgm/1.0"
WORK="$(mktemp -d /tmp/juno_fgm_discover.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT

curl -fsS --retry 5 --user-agent "$UA" -o "$WORK/INDEX.TAB" "$BASE/INDEX/INDEX.TAB"

python3 -I - "$WORK/INDEX.TAB" > "$WORK/selected.tsv" <<'EOF'
import re, sys
rows = open(sys.argv[1], encoding="ascii", newline="").read().replace("\r\n", "\n").split("\n")
for line in rows[1:]:
    if not line.strip():
        continue
    sid = line[15:31].strip()
    spec = line[134:196].strip()
    md5 = line[217:249]
    m = re.fullmatch(r"DATA/JUPITER/PC/PERI-(\d\d)/(fgm_jno_l3_\d{7}pc_pj(\d\d)_r1s_v\d\d)\.lbl", spec)
    if sid == "PC 1 SECOND" and m and m.group(1) == m.group(3):
        print(f"{m.group(1)}\t{spec[:-4]}\t{md5}")
EOF

printf 'perijove\tstem\tlabel_md5\tlabel_bytes\tsts_bytes\tsts_md5\ttable_offset\trows\n' > "$OUT.tmp"
while IFS=$'\t' read -r pj stem lmd5; do
  lbl="$WORK/$(basename "$stem").lbl"
  curl -fsS --retry 5 --user-agent "$UA" -o "$lbl" "$BASE/$stem.lbl"
  got="$(md5sum "$lbl" | cut -d' ' -f1)"
  [[ "$got" == "$lmd5" ]] || { echo "label MD5 mismatch $stem: $got vs $lmd5" >&2; exit 1; }
  read -r smd5 off rows < <(python3 -I - "$lbl" <<'EOF'
import re, sys
t = open(sys.argv[1], encoding="ascii").read()
md5 = re.search(r'^MD5_CHECKSUM\s*=\s*"([0-9a-f]{32})"', t, re.M).group(1)
off = re.search(r'^\^TABLE\s*=\s*\("[^"]+",\s*(\d+)<BYTES>\)', t, re.M).group(1)
rows = re.search(r'^\s*ROWS\s*=\s*(\d+)', t, re.M).group(1)
print(md5, off, rows)
EOF
)
  len="$(curl -fsSI --retry 5 --user-agent "$UA" "$BASE/$stem.sts" | tr -d '\r' | awk 'tolower($1)=="content-length:" {print $2}' | tail -1)"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$pj" "$stem" "$lmd5" "$(stat -c %s "$lbl")" "$len" "$smd5" "$off" "$rows" >> "$OUT.tmp"
done < "$WORK/selected.tsv"
mv "$OUT.tmp" "$OUT"
echo "wrote $(($(wc -l < "$OUT") - 1)) products to $OUT"
