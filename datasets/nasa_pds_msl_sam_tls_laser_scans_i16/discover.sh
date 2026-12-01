#!/usr/bin/env bash
# Metadata-only discovery for nasa_pds_msl_sam_tls_laser_scans_i16.
#
# Resolves every MSL SAM TLS Level-0 science scan product of volume
# mslsam_1xxx (bundle urn:nasa:pds:msl_sam, collection data_level0) and pins
# URL and exact byte size of its .tab table and .xml PDS4 label in sources.tsv.
#
# 1. collection_data_level0_inventory.csv lists every product LIDVID. Kept:
#    LIDs matching sm<eid>f<sol>rdr0__<mode>_tls_<gas>_<nnn> with
#    mode in {adir, spyr, amet} and gas in {co2, h2o, ch4}. TLS housekeeping
#    (__<mode>_hk__tlshkxx) is not a scan and is excluded. One version per LID
#    (the inventory lists exactly one). The file-name suffix _<n> is the SAM
#    msl:product_version_id, which does not always follow the PDS version_id
#    (e.g. LIDVID ...adir_tls_co2_001::2.0 of eid25762 is stored as *_1.tab),
#    so the file is resolved from the listing: exactly one <product>_<n>.tab
#    and matching .xml must exist.
# 2. The IIS directory listing of every data/eid<eid>/level0/ directory gives
#    the byte size of each .tab and .xml; a product missing from its listing
#    is fatal.
#
# No data tables are fetched here (listings and the inventory only).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CANDIDATE_ID="nasa_pds_msl_sam_tls_laser_scans_i16"
BASE="https://pds-geosciences.wustl.edu/msl/msl-m-sam-2-rdr-l0-v1/mslsam_1xxx"
WORK="${DISCOVER_TMP:-/tmp/autocollect/$CANDIDATE_ID/discover}"
mkdir -p "$WORK/listings"

curl -fsS --retry 5 --retry-delay 5 --max-time 300 -o "$WORK/inventory.csv" \
  "$BASE/data/collection_data_level0_inventory.csv"
echo "inventory sha256=$(sha256sum "$WORK/inventory.csv" | cut -d' ' -f1) bytes=$(stat -c %s "$WORK/inventory.csv")"

python3 -I - "$WORK/inventory.csv" > "$WORK/eids.txt" <<'PY'
import re, sys
pat = re.compile(r"^P,urn:nasa:pds:msl_sam:data_level0:(sm(\d{5})f\d{4}rdr0__(adir|spyr|amet)_tls_(co2|h2o|ch4)_\d{3})::(\d+)\.(\d+)$")
eids = set()
for line in open(sys.argv[1], encoding="ascii").read().splitlines():
    m = pat.match(line.strip())
    if m:
        eids.add(m.group(2))
print("\n".join(sorted(eids)))
PY
echo "experiment directories: $(wc -l < "$WORK/eids.txt")"

while read -r eid; do
  out="$WORK/listings/eid$eid.html"
  [[ -s "$out" ]] && continue
  curl -fsS --retry 5 --retry-delay 5 --max-time 300 -o "$out.part" "$BASE/data/eid$eid/level0/"
  mv "$out.part" "$out"
done < "$WORK/eids.txt"

python3 -I - "$WORK/inventory.csv" "$WORK/listings" "$BASE" > "$RECIPE_DIR/sources.tsv" <<'PY'
import re, sys
from pathlib import Path
inv, ldir, base = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
pat = re.compile(r"^P,urn:nasa:pds:msl_sam:data_level0:(sm(\d{5})f(\d{4})rdr0__(adir|spyr|amet)_tls_(co2|h2o|ch4)_(\d{3}))::(\d+)\.(\d+)$")
entry = re.compile(r"(\d+) <A HREF=\"[^\"]+\">([^<]+)</A>")
products = []
for line in open(inv, encoding="ascii").read().splitlines():
    m = pat.match(line.strip())
    if m:
        products.append(m)
if len({m.group(1) for m in products}) != len(products):
    raise SystemExit("duplicate LID in inventory")
sizes = {}
for html in ldir.glob("eid*.html"):
    eid = html.stem[3:]
    for size, name in entry.findall(html.read_text(encoding="latin-1")):
        sizes[(eid, name)] = int(size)
stems = {}
for (eid, name) in sizes:
    t = re.fullmatch(r"(sm\d{5}f\d{4}rdr0__\w+?)_(\d+)\.tab", name)
    if t:
        stems.setdefault((eid, t.group(1)), []).append(f"{t.group(1)}_{t.group(2)}")
rows = []
for m in products:
    prod, eid, sol, mode, gas, nnn, vmaj, vmin = m.groups()
    cands = stems.get((eid, prod), [])
    if len(cands) != 1:
        raise SystemExit(f"{prod}: expected exactly one .tab in listing, found {cands}")
    stem = cands[0]
    tab, xml = sizes.get((eid, stem + ".tab")), sizes.get((eid, stem + ".xml"))
    if tab is None or xml is None:
        raise SystemExit(f"{stem}: missing .tab or .xml in directory listing")
    rows.append((eid, prod, sol, mode, gas, nnn, f"{vmaj}.{vmin}", stem, tab, xml))
rows.sort(key=lambda r: (r[0], r[1]))
print("\t".join(["ordinal", "eid", "product", "sol", "mode", "gas", "scan_number", "version_id",
                 "file_stem", "tab_url", "tab_bytes", "xml_url", "xml_bytes"]))
for i, (eid, prod, sol, mode, gas, nnn, ver, stem, tab, xml) in enumerate(rows, 1):
    url = f"{base}/data/eid{eid}/level0/{stem}"
    print("\t".join(map(str, [i, eid, prod, int(sol), mode, gas, nnn, ver, stem, url + ".tab", tab, url + ".xml", xml])))
PY

python3 -I - "$RECIPE_DIR/sources.tsv" <<'PY'
import collections, csv, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8", newline=""), delimiter="\t"))
print("products", len(rows), "eids", len({r["eid"] for r in rows}))
print("by gas", dict(collections.Counter(r["gas"] for r in rows)))
print("by mode", dict(collections.Counter((r["mode"], r["gas"]) for r in rows)))
print("tab sizes", dict(collections.Counter(r["tab_bytes"] for r in rows)))
print("tab bytes", sum(int(r["tab_bytes"]) for r in rows), "xml bytes", sum(int(r["xml_bytes"]) for r in rows))
PY
echo "sources.tsv sha256=$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)"
