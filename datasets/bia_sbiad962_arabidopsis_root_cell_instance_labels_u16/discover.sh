#!/usr/bin/env bash
# Documents how scripts/selection.tsv was resolved (not part of the
# download/build path). Fetches the annotation file list, applies the
# selection rule, and range-probes each selected TIFF (first 4 KiB + last
# 40,000 bytes) to pin ETag, slice count and first strip offset by walking the
# complete IFD chain. Output goes to $DISCOVER_DIR (default under /tmp); the
# proposed selection rows are printed to stdout for comparison.
#
# Selection rule: allocate picks proportionally to replicate size
# (Venus_rep1: 25 files, Venus_rep2: 12 files -> 6 : 3). Within each
# (replicate, genotype) group take the lowest root numbers WITH COMPLETE
# ANNOTATION: 2 per genotype in Venus_rep1, 1 per genotype in Venus_rep2.
# Excluded (incomplete annotation, see INCOMPLETE below): Venus_rep1
# Ler_FLCVenus_root2.tif, whose deposited annotation ends at z=55 (z=54 has
# 360 labels, z=55 has 14, z=56..77 are all-zero, i.e. "not annotated").
# Result: rep1 Ler roots 1+3, fca1 roots 1+2, fca3 roots 1+2; rep2 root 1 of
# each genotype. 9 whole volumes, 758 slices, 794,820,608 primary bytes.
# Completeness of the picked volumes is enforced by the build (any all-zero
# slice is fatal).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${DISCOVER_DIR:-/tmp/autocollect/bia_sbiad962_discover}"
BASE="https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/962/S-BIAD962"
C=(curl --fail --silent --show-error --location --retry 10 --retry-delay 3 --retry-all-errors --max-time 120)
mkdir -p "$OUT/probe"
"${C[@]}" -o "$OUT/annotation_file_list.json" "$BASE/Files/annotation_file_list.json"
python3 -I - "$OUT/annotation_file_list.json" > "$OUT/selected_paths.txt" <<'PY'
import json, re, sys
rx = re.compile(r"segmentations/(Venus_rep[12])/corrected_segmentations/((Ler|fca1|fca3)_?FLC[Vv]enus_root(\d+)\.tif)$")
take = {"Venus_rep1": 2, "Venus_rep2": 1}
# Files whose deposited annotation stops partway through the root (all-zero
# trailing slices found when building the first selection).
INCOMPLETE = {("Venus_rep1", "Ler", 2): "annotation ends at z=55; z=56..77 all-zero"}
groups = {}
for e in json.load(open(sys.argv[1])):
    m = rx.search(e["path"])
    if m:
        groups.setdefault((m.group(1), m.group(3)), []).append((int(m.group(4)), m.group(2), e["size"], e["path"]))
for (rep, geno) in sorted(groups):
    ok = [g for g in sorted(groups[(rep, geno)]) if (rep, geno, g[0]) not in INCOMPLETE]
    for root, name, size, path in ok[:take[rep]]:
        print("\t".join([rep, name, geno, str(root), str(size), path]))
PY
while IFS=$'\t' read -r rep name geno root size path; do
  stem="${rep}__${name%.tif}"
  "${C[@]}" -r 0-4095 -o "$OUT/probe/$stem.head" "$BASE/Files/$path"
  "${C[@]}" -r -40000 -D "$OUT/probe/$stem.hdr" -o "$OUT/probe/$stem.tail" "$BASE/Files/$path"
done < "$OUT/selected_paths.txt"
python3 -I - "$RECIPE_DIR/scripts" "$OUT" <<'PY'
import re, sys
sys.path.insert(0, sys.argv[1])
import tiff_stack as t
out = sys.argv[2]
for line in open(out + "/selected_paths.txt"):
    rep, name, geno, root, size, path = line.rstrip("\n").split("\t")
    stem = f"{out}/probe/{rep}__{name[:-4]}"
    hdr = open(stem + ".hdr").read()
    total = int(re.search(r"Content-Range: bytes \d+-\d+/(\d+)", hdr).group(1))
    etag = re.findall(r'ETag: "([^"]+)"', hdr)[-1]
    assert total == int(size)
    h = open(stem + ".head", "rb").read(); tl = open(stem + ".tail", "rb").read(); toff = total - len(tl)
    def read(o, n):
        if o + n <= len(h): return h[o:o + n]
        if o >= toff: return tl[o - toff:o - toff + n]
        raise KeyError(o)
    lay = t.parse_layout(read, total)
    print("\t".join([rep, name, geno, root, size, etag, str(lay["slices"]), str(lay["strip_offset0"]), "-"]))
PY
