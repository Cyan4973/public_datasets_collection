#!/usr/bin/env bash
# Documents how sources.tsv was resolved. Metadata only: it fetches the volume
# MD5 manifest (2.9 MB) and the first 4 KB (range GET) of each selected KBR1A
# .asc plus its 1 KB PDS3 label, never a whole data file.
#
# Scope rule (deterministic):
#   - the population is every date YYYY_MM_DD for which the volume MD5 manifest
#     grail_0101_230316.md5 lists level_1a\<date>\kbr1a_<date>_{a,b}_04.asc
#     (197 dates, 2012_03_01 .. 2012_12_14, 394 products);
#   - 30 dates are taken evenly spaced by index over the sorted date list,
#     index k_i = round(i * (197 - 1) / 29), i = 0..29 (Python round);
#   - spacecraft alternates: GRAIL-A for even i, GRAIL-B for odd i.
#   So each selected product is one spacecraft-day; no day is taken twice.
#
# Usage: bash discover.sh OUT_SOURCES_TSV [SCRATCH_DIR]
set -euo pipefail
OUT="${1:?usage: discover.sh OUT_SOURCES_TSV [SCRATCH_DIR]}"
SCRATCH="${2:-$(mktemp -d)}"
ROOT="https://pds-geosciences.wustl.edu/grail/grail-l-lgrs-3-cdr-v1"
BASE="$ROOT/grail_0101/level_1a"
CURL=(curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 120)
N_PICK=30
mkdir -p "$SCRATCH"

"${CURL[@]}" -o "$SCRATCH/grail_0101_230316.md5" "$ROOT/grail_0101_230316.md5"
tr -d '\r' < "$SCRATCH/grail_0101_230316.md5" \
  | grep -iE 'level_1a\\2012_[0-9]{2}_[0-9]{2}\\kbr1a_2012_[0-9]{2}_[0-9]{2}_[ab]_04\.(asc|lbl)$' \
  | awk '{print tolower($1), $2}' > "$SCRATCH/kbr1a_all.txt"

python3 -I - "$SCRATCH/kbr1a_all.txt" "$N_PICK" > "$SCRATCH/pick.txt" <<'PY'
import re, sys
path, n = sys.argv[1], int(sys.argv[2])
md5 = {}
for line in open(path):
    digest, name = line.split()
    md5[name.split("\\")[-1].lower()] = digest
dates = sorted({re.match(r"kbr1a_(\d{4}_\d\d_\d\d)_", k).group(1) for k in md5})
for d in dates:
    for sc in "ab":
        for ext in ("asc", "lbl"):
            assert f"kbr1a_{d}_{sc}_04.{ext}" in md5, (d, sc, ext)
assert len(dates) == 197, len(dates)
for i in range(n):
    d = dates[round(i * (len(dates) - 1) / (n - 1))]
    sc = "ab"[i % 2]
    stem = f"kbr1a_{d}_{sc}_04"
    print(d, sc, stem + ".asc", md5[stem + ".asc"], md5[stem + ".lbl"])
PY

printf 'date\tspacecraft\tfile\tasc_md5\thttp_bytes\theader_records\tdata_records\tfirst_time\tlast_time\tlabel_md5\n' > "$OUT.part"
while read -r date sc name ascmd5 lblmd5; do
  "${CURL[@]}" -r 0-4095 -D "$SCRATCH/h" -o "$SCRATCH/head.asc" "$BASE/$date/$name" < /dev/null
  total="$(grep -i '^content-range:' "$SCRATCH/h" | tail -1 | sed -E 's#.*/([0-9]+).*#\1#' | tr -d '\r')"
  "${CURL[@]}" -o "$SCRATCH/label.lbl" "$BASE/$date/${name%.asc}.lbl" < /dev/null
  [ "$(md5sum "$SCRATCH/label.lbl" | cut -d' ' -f1)" = "$lblmd5" ] || { echo "label MD5 mismatch $name" >&2; exit 1; }
  python3 -I - "$SCRATCH/head.asc" "$date" "$sc" "$name" "$ascmd5" "$total" "$lblmd5" >> "$OUT.part" <<'PY'
import sys
path, date, sc, name, md5, total, lblmd5 = sys.argv[1:]
lines = open(path, "rb").read().decode("ascii").split("\r\n")
hdr, nhead = {}, None
for i, ln in enumerate(lines):
    if ln == "END OF HEADER":
        nhead = i
        break
    k, _, v = ln.partition(":")
    hdr.setdefault(k.strip(), v.strip())
assert nhead is not None, name
assert int(hdr["NUMBER OF HEADER RECORDS"]) == nhead, (name, nhead)
assert hdr["SATELLITE NAME"] == "GRAIL " + sc.upper(), (name, hdr["SATELLITE NAME"])
assert hdr["PROCESS LEVEL (1A OR 1B)"] == "1A", name
first = hdr["TIME FIRST OBS(SEC PAST EPOCH)"].split()[0]
last = hdr["TIME LAST OBS(SEC PAST EPOCH)"].split()[0]
print("\t".join([date, sc, name, md5, total, str(nhead), hdr["NUMBER OF DATA RECORDS"], first, last, lblmd5]))
PY
done < "$SCRATCH/pick.txt"
mv "$OUT.part" "$OUT"
awk -F'\t' 'NR>1 {n++; b+=$5; r+=$7} END {print n " files, " b " bytes, " r " header data records"}' "$OUT"
