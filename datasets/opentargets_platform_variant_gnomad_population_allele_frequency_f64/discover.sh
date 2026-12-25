#!/usr/bin/env bash
# Discovery (authoring aid, not part of the acceptance path): resolve the pinned
# Open Targets Platform 26.12 variant-index part list and write parts.tsv.
#
#   bash discover.sh <work_dir> > parts.tsv
#   DISCOVER_GROUPS="00022 00023" bash discover.sh <work_dir>   # resume selected groups
#
# Small metadata requests only: the directory listing, a 4-byte head range and
# a 64 KiB tail range per selected part, and the ~16 KB populationName column
# chunk per selected part (to pin its sha256 and check the population labels).
#
# Selection rule: parts are named part-<CC>-<KKKKK>.parquet where CC is one of
# 25 chromosome groups (00000..00024) and KKKKK the position-sorted chunk
# within the group (~50,000 variants each). Within every group keep chunks with
# KKKKK % 3 == 0 (every 3rd, starting at the first), so every chromosome group
# is represented. Groups are in lexicographic chromosome order (00000 chr1,
# 00001..00010 chr10..19, 00011 chr2, 00012..00014 chr20..22, 00015..00021
# chr3..9, 00022 chrMT, 00023 chrX, 00024 chrY). Excluded: 00022 chrMT (one part,
# no gnomAD v4 frequencies: every alleleFrequencies list is empty) and 00024
# chrY (one 125 KB part, a few hundred variants).
set -euo pipefail
WORK="${1:?usage: discover.sh <work_dir>}"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://ftp.ebi.ac.uk/pub/databases/opentargets/platform/26.12/output/variant"
PY="$RECIPE_DIR/scripts/otvariant.py"
mkdir -p "$WORK"
C=(curl -sS -fL --retry 30 --retry-delay 5 --retry-all-errors --max-time 300)

"${C[@]}" -o "$WORK/listing.html" "$BASE/"
grep -o 'href="part-[0-9]\{5\}-[0-9]\{5\}\.parquet"' "$WORK/listing.html" | sed 's/^href="//; s/"$//' \
  | sort -u > "$WORK/all_parts.txt"
echo "listed $(wc -l < "$WORK/all_parts.txt") parts" >&2

printf '#%s\n' "$(printf 'part\tsize\tetag\tfooter_len\tfooter_sha256\trows\tchromosome\tpop_start\tpop_len\taf_start\taf_len\taf_num_values\tlist_entries\tpop_chunk_sha256')"
while read -r part; do
  grp="${part:5:5}"; k="${part:11:5}"
  case "$grp" in 00022|00024) continue ;; esac
  if [ -n "${DISCOVER_GROUPS:-}" ]; then case " $DISCOVER_GROUPS " in *" $grp "*) ;; *) continue ;; esac; fi
  [ $((10#$k % 3)) -eq 0 ] || continue
  d="$WORK/$part.d"; mkdir -p "$d"
  "${C[@]}" -r 0-3 -D "$d/head.hdr" -o "$d/head.bin" "$BASE/$part"
  [ "$(head -c 4 "$d/head.bin")" = "PAR1" ] || { echo "ERROR: $part lacks leading PAR1" >&2; exit 1; }
  size="$(tr -d '\r' < "$d/head.hdr" | grep -i '^content-range:' | tail -1 | sed 's#.*/##')"
  etag="$(tr -d '\r' < "$d/head.hdr" | grep -i '^etag:' | tail -1 | awk '{print $2}' | tr -d '"')"
  "${C[@]}" -r $((size - 65536))-$((size - 1)) -o "$d/tail64k.bin" "$BASE/$part"
  flen="$(python3 -I -B "$PY" footer-meta --tail "$d/tail64k.bin")"
  tail -c $((flen + 8)) "$d/tail64k.bin" > "$d/footer.bin"
  # populationName chunk range from the parsed footer
  read -r ps pl < <(python3 -I -B - "$RECIPE_DIR/scripts" "$d/footer.bin" "$size" <<'PYEOF'
import sys
sys.path.insert(0, sys.argv[1])
import otvariant as ov, otpq
info = ov.parse_footer(open(sys.argv[2], "rb").read(), int(sys.argv[3]))
s, l = otpq.chunk_range(info["pop"])
print(s, l)
PYEOF
)
  "${C[@]}" -r "$ps-$((ps + pl - 1))" -o "$d/pop.bin" "$BASE/$part"
  python3 -I -B "$PY" footer-row --part "$part" --size "$size" --etag "$etag" --tail "$d/footer.bin" --pop-chunk "$d/pop.bin"
  echo "resolved $part size=$size" >&2
done < "$WORK/all_parts.txt"
