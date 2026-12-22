#!/usr/bin/env bash
# Documentation / re-derivation of scripts/pins.tsv (NOT run by download.sh).
#
# Usage: bash discover.sh [OUT_DIR]   (default /tmp/autocollect/<id>/discover)
#
# 1. list https://ftp.ensembl.org/pub/release-113/gtf/ (342 species dirs);
# 2. fetch every species directory listing, keep dirs that publish a
#    <Species>.<Assembly>.113.chr.gtf.gz file (169 on 2026-12-21);
# 3. drop the two non-vertebrate model organisms that ftp.ensembl.org carries
#    (drosophila_melanogaster, ciona_intestinalis);
# 4. one assembly per Latin binomial: binomial = first two "_" tokens of the
#    directory name; among dirs sharing a binomial keep the SHORTEST directory
#    name (ties: alphabetical).  This keeps the reference dir (mus_musculus,
#    sus_scrofa, ovis_aries, gallus_gallus, ...) and drops strain/breed/
#    haplotype assemblies (15 mouse strains, 8 extra sheep, 6 extra pig, ...).
#    canis_lupus -> canis_lupus_familiaris; heterocephalus_glaber -> _male.
#    Result: 118 species;
# 5. HEAD each kept file (Content-Length) and read its line in the species
#    CHECKSUMS file (BSD `sum -r`: 16-bit checksum + 1 KiB block count).
# Writes OUT_DIR/pins.tsv in the same format as scripts/pins.tsv; diff them.
set -euo pipefail
OUT="${1:-/tmp/autocollect/ensembl_release113_gtf_exon_start_u32/discover}"
B="https://ftp.ensembl.org/pub/release-113/gtf"
mkdir -p "$OUT/listings" "$OUT/checksums" "$OUT/heads"
curl -fsSL --max-time 120 "$B/" -o "$OUT/root.html"
grep -o 'href="[a-z0-9_]*/"' "$OUT/root.html" | sed 's/href="//;s/\/"//' > "$OUT/species.txt"
while read -r sp; do
  [[ -s "$OUT/listings/$sp.html" ]] || curl -fsSL --max-time 120 --retry 3 "$B/$sp/" -o "$OUT/listings/$sp.html"
done < "$OUT/species.txt"
python3 -I - "$OUT" <<'EOF'
import re, sys, pathlib
out = pathlib.Path(sys.argv[1])
nonvert = {"drosophila_melanogaster", "ciona_intestinalis"}
by = {}
for sp in out.joinpath("species.txt").read_text().split():
    html = out.joinpath("listings", sp + ".html").read_text(errors="replace")
    m = re.findall(r'href="([^"/]+\.113\.chr\.gtf\.gz)"', html)
    if not m or sp in nonvert:
        continue
    assert len(m) == 1, (sp, m)
    by.setdefault("_".join(sp.split("_")[:2]), []).append((len(sp), sp, m[0]))
sel = [sorted(v)[0] for _, v in sorted(by.items())]
out.joinpath("selected.txt").write_text("".join(f"{d} {f}\n" for _, d, f in sel))
print(f"selected {len(sel)} species")
EOF
while read -r d f; do
  curl -fsSL --max-time 120 --retry 3 "$B/$d/CHECKSUMS" -o "$OUT/checksums/$d"
  curl -fsSI --max-time 120 --retry 3 "$B/$d/$f" -o "$OUT/heads/$d"
done < "$OUT/selected.txt"
python3 -I - "$OUT" <<'EOF'
import re, sys, pathlib
out = pathlib.Path(sys.argv[1])
rows = ["# species_dir\tfile\tsize_bytes\tbsd_sum\tbsd_blocks_1k\n"]
for line in out.joinpath("selected.txt").read_text().splitlines():
    d, f = line.split()
    size = int(re.findall(r"Content-Length: (\d+)", out.joinpath("heads", d).read_text())[-1])
    ck = [x.split() for x in out.joinpath("checksums", d).read_text().splitlines() if x.split()[-1:] == [f]]
    assert len(ck) == 1, (d, ck)
    s, b = int(ck[0][0]), int(ck[0][1])
    assert b == (size + 1023) // 1024, (d, size, b)
    rows.append(f"{d}\t{f}\t{size}\t{s:05d}\t{b}\n")
out.joinpath("pins.tsv").write_text("".join(rows))
print(f"wrote {out / 'pins.tsv'} ({len(rows) - 1} files)")
EOF
