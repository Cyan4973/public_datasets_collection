#!/usr/bin/env bash
# Metadata-only discovery for nasa_pds_msl_sam_gc_tcd_raw_chromatogram_u16.
#
# Resolves every MSL SAM gas-chromatograph raw TCD Level-0 product
# (gc__rawxxxx) of PDS3 volume MSL-M-SAM-2-RDR-L0-V1.0 (mslsam_1xxx) and pins
# it in sources.tsv:
#
# 1. collection_data_level0_inventory.csv lists every product LIDVID. Kept:
#    LIDs sm<eid>f<sol>rdr0__<mode>_gc__rawxxxx (65 on 2026-12-20; modes
#    spyr, sder, csol). The inventory lists exactly one version per LID.
# 2. The IIS listing of each data/eid<eid>/level0/ directory gives the file
#    name (the _<n> suffix is the SAM PRODUCT_VERSION_ID, which is resolved
#    from the listing, never guessed: _2 for older runs, _1 for the newest)
#    and the byte size of the .tab and the PDS3 .lbl.
# 3. Every PDS3 .lbl (about 6 KB) is fetched to pin its SHA-256, FILE_RECORDS,
#    SAM_GC_COLUMN_NUMBER/DESCRIPTION and experiment description, and to check
#    that .tab size == FILE_RECORDS x 46. Labels whose GC column description
#    says "no TCD" (column 1, MXT20 without the thermal-conductivity detector)
#    are marked fetch_tab=0: their tables carry no TCD signal (all-zero GC1,
#    TCD OFFSET 4095 in every probed window) and download.sh does not fetch
#    them.
#
# No data tables are fetched here.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CANDIDATE_ID="nasa_pds_msl_sam_gc_tcd_raw_chromatogram_u16"
BASE="https://pds-geosciences.wustl.edu/msl/msl-m-sam-2-rdr-l0-v1/mslsam_1xxx"
WORK="${DISCOVER_TMP:-/tmp/autocollect/$CANDIDATE_ID/discover}"
mkdir -p "$WORK/listings" "$WORK/labels"

curl -fsS --retry 5 --retry-delay 5 --max-time 300 -o "$WORK/inventory.csv" \
  "$BASE/data/collection_data_level0_inventory.csv"
echo "inventory sha256=$(sha256sum "$WORK/inventory.csv" | cut -d' ' -f1) bytes=$(stat -c %s "$WORK/inventory.csv")"

grep -oE 'sm[0-9]{5}f[0-9]{4}rdr0__[a-z]{4}_gc__rawxxxx::' "$WORK/inventory.csv" | cut -c3-7 | sort -u > "$WORK/eids.txt"
echo "experiment directories: $(wc -l < "$WORK/eids.txt")"

while read -r eid; do
  out="$WORK/listings/eid$eid.html"
  [[ -s "$out" ]] && continue
  curl -fsS --retry 5 --retry-delay 5 --max-time 300 -o "$out.part" "$BASE/data/eid$eid/level0/"
  mv "$out.part" "$out"
done < "$WORK/eids.txt"

# Resolve file stems from listings, then fetch labels.
python3 -I - "$WORK/inventory.csv" "$WORK/listings" > "$WORK/stems.tsv" <<'PY'
import re, sys
from pathlib import Path
pat = re.compile(r"^P,urn:nasa:pds:msl_sam:data_level0:(sm(\d{5})f(\d{4})rdr0__([a-z]{4})_gc__rawxxxx)::(\d+\.\d+)$")
entry = re.compile(r"(\d+) <A HREF=\"[^\"]+\">([^<]+)</A>")
prods = [pat.match(l.strip()) for l in open(sys.argv[1], encoding="ascii").read().splitlines()]
prods = [m for m in prods if m]
if len({m.group(1) for m in prods}) != len(prods):
    raise SystemExit("duplicate LID in inventory")
for m in prods:
    prod, eid, sol, mode, ver = m.groups()
    html = (Path(sys.argv[2]) / f"eid{eid}.html").read_text(encoding="latin-1")
    sizes = {name: int(size) for size, name in entry.findall(html)}
    stems = sorted({n[:-4] for n in sizes if re.fullmatch(re.escape(prod) + r"_\d+\.tab", n)})
    if len(stems) != 1:
        raise SystemExit(f"{prod}: expected exactly one .tab, found {stems}")
    stem = stems[0]
    if stem + ".lbl" not in sizes:
        raise SystemExit(f"{stem}: no .lbl in listing")
    print("\t".join([eid, prod, str(int(sol)), mode, ver, stem, str(sizes[stem + ".tab"]), str(sizes[stem + ".lbl"])]))
PY

while IFS=$'\t' read -r eid prod sol mode ver stem tabb lblb; do
  out="$WORK/labels/$stem.lbl"
  [[ -s "$out" ]] && continue
  curl -fsS --retry 5 --retry-delay 5 --max-time 300 -o "$out.part" "$BASE/data/eid$eid/level0/$stem.lbl"
  mv "$out.part" "$out"
done < "$WORK/stems.tsv"

python3 -I - "$WORK/stems.tsv" "$WORK/labels" "$BASE" > "$RECIPE_DIR/sources.tsv" <<'PY'
import hashlib, re, sys
from pathlib import Path
stems, ldir, base = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
def kw(text, key):
    m = re.search(r"^\s*" + re.escape(key) + r"\s*=\s*(\"[^\"]*\"|\S+)", text, re.M)
    if not m:
        raise SystemExit(f"label keyword {key} missing")
    return re.sub(r"\s+", " ", m.group(1).strip('"')).strip()
print("\t".join(["ordinal", "eid", "product", "sol", "mode", "version_id", "file_stem", "gc_column",
                 "gc_column_description", "experiment_description", "file_records", "fetch_tab",
                 "tab_url", "tab_bytes", "lbl_url", "lbl_bytes", "lbl_sha256"]))
rows = [l.split("\t") for l in open(stems, encoding="ascii").read().splitlines()]
rows.sort(key=lambda r: r[0])
for i, (eid, prod, sol, mode, ver, stem, tabb, lblb) in enumerate(rows, 1):
    raw = (ldir / f"{stem}.lbl").read_bytes()
    if len(raw) != int(lblb):
        raise SystemExit(f"{stem}: label size differs from listing")
    t = raw.decode("ascii")
    recs = int(kw(t, "FILE_RECORDS"))
    if kw(t, "RECORD_BYTES") != "46" or int(kw(t, "ROWS")) != recs - 1 or int(tabb) != recs * 46:
        raise SystemExit(f"{stem}: geometry mismatch")
    if kw(t, "PRODUCT_ID") != stem.upper() or kw(t, "MSL:SAM_EXPERIMENT_ID") != eid:
        raise SystemExit(f"{stem}: identity mismatch")
    col = kw(t, "MSL:SAM_GC_COLUMN_NUMBER")
    cdesc = kw(t, "MSL:SAM_GC_COLUMN_DESCRIPTION")
    edesc = kw(t, "MSL:SAM_EXPERIMENT_DESCRIPTION")
    fetch = "0" if "no TCD" in cdesc else "1"
    url = f"{base}/data/eid{eid}/level0/{stem}"
    print("\t".join([str(i), eid, prod, sol, mode, ver, stem, col, cdesc, edesc, str(recs), fetch,
                     url + ".tab", tabb, url + ".lbl", lblb, hashlib.sha256(raw).hexdigest()]))
PY

python3 -I - "$RECIPE_DIR/sources.tsv" <<'PY'
import collections, csv, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8", newline=""), delimiter="\t"))
fetch = [r for r in rows if r["fetch_tab"] == "1"]
print("products", len(rows), "fetch_tab", len(fetch))
print("by column", dict(collections.Counter((r["gc_column"], r["fetch_tab"]) for r in rows)))
print("by mode", dict(collections.Counter(r["mode"] for r in rows)))
print("tab bytes (fetched)", sum(int(r["tab_bytes"]) for r in fetch),
      "lbl bytes", sum(int(r["lbl_bytes"]) for r in rows))
PY
echo "sources.tsv sha256=$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)"
