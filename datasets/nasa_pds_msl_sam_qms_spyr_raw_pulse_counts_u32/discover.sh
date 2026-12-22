#!/usr/bin/env bash
# Metadata-only discovery for nasa_pds_msl_sam_qms_spyr_raw_pulse_counts_u32.
#
# Resolves every MSL SAM raw quadrupole-mass-spectrometer Level-0 table of a
# solid-sample pyrolysis experiment (LID sm<eid>f<sol>rdr0__spyr_qms_rawqmsx)
# in PDS volume MSL-M-SAM-2-RDR-L0-V1.0 (mslsam_1xxx) and pins it in
# sources.tsv:
#
# 1. collection_data_level0_inventory.csv lists every product LIDVID. Kept:
#    LIDs *__spyr_qms_rawqmsx (114 on 2026-12-22). Not kept: the adir
#    (atmosphere direct, 42), sder (derivatization, 13) and the ange/cgas/
#    csol/scmb calibration/combustion (10) rawqmsx products.
# 2. The data/ listing gives the real experiment directory name (a few are
#    upper-case EID<nnnnn>; none of the spyr ones on 2026-12-22, but it is
#    resolved, never guessed). The IIS listing of <dir>/level0/ gives the file
#    stem (_<n> = PRODUCT_VERSION_ID: _2 for older runs, _1 for the newest)
#    and the byte sizes of the .tab and its PDS3 .lbl.
# 3. Every PDS3 .lbl (~6 KB) is fetched to pin its SHA-256, FILE_RECORDS,
#    experiment description and START/STOP times, and to check that the .tab
#    size == FILE_RECORDS x 65 and the five column names.
#
# No data tables are fetched here.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CANDIDATE_ID="nasa_pds_msl_sam_qms_spyr_raw_pulse_counts_u32"
BASE="https://pds-geosciences.wustl.edu/msl/msl-m-sam-2-rdr-l0-v1/mslsam_1xxx"
WORK="${DISCOVER_TMP:-/tmp/autocollect/$CANDIDATE_ID/discover}"
mkdir -p "$WORK/listings" "$WORK/labels"

curl -fsS --retry 5 --retry-delay 5 --max-time 300 -o "$WORK/inventory.csv" \
  "$BASE/data/collection_data_level0_inventory.csv"
echo "inventory sha256=$(sha256sum "$WORK/inventory.csv" | cut -d' ' -f1) bytes=$(stat -c %s "$WORK/inventory.csv")"
curl -fsS --retry 5 --retry-delay 5 --max-time 300 -o "$WORK/data.html" "$BASE/data/"

grep -oE 'sm[0-9]{5}f[0-9]{4}rdr0__spyr_qms_rawqmsx::' "$WORK/inventory.csv" | cut -c3-7 | sort -u > "$WORK/eids.txt"
echo "spyr rawqmsx experiments: $(wc -l < "$WORK/eids.txt")"

while read -r eid; do
  dir="$(grep -oiE "/data/eid$eid/\"" "$WORK/data.html" | head -1 | cut -d/ -f3)"
  [[ -n "$dir" ]] || { echo "no data/ directory for eid $eid" >&2; exit 1; }
  echo "$eid $dir" >> "$WORK/dirs.new"
  out="$WORK/listings/$eid.html"
  [[ -s "$out" ]] && continue
  curl -fsS --retry 5 --retry-delay 5 --max-time 300 -o "$out.part" "$BASE/data/$dir/level0/"
  mv "$out.part" "$out"
done < "$WORK/eids.txt"
mv "$WORK/dirs.new" "$WORK/dirs.txt"

python3 -I - "$WORK/inventory.csv" "$WORK/listings" "$WORK/dirs.txt" > "$WORK/stems.tsv" <<'PY'
import re, sys
from pathlib import Path
pat = re.compile(r"^P,urn:nasa:pds:msl_sam:data_level0:(sm(\d{5})f(\d{4})rdr0__spyr_qms_rawqmsx)::(\d+\.\d+)$")
entry = re.compile(r"(\d+) <A HREF=\"[^\"]+\">([^<]+)</A>")
dirs = dict(l.split() for l in open(sys.argv[3]))
prods = [pat.match(l.strip()) for l in open(sys.argv[1], encoding="ascii").read().splitlines()]
prods = [m for m in prods if m]
if len({m.group(1) for m in prods}) != len(prods):
    raise SystemExit("duplicate LID in inventory")
for m in prods:
    prod, eid, sol, ver = m.groups()
    html = (Path(sys.argv[2]) / f"{eid}.html").read_text(encoding="latin-1")
    sizes = {name: int(size) for size, name in entry.findall(html)}
    stems = sorted({n[:-4] for n in sizes if re.fullmatch(re.escape(prod) + r"_\d+\.tab", n)})
    if len(stems) != 1:
        raise SystemExit(f"{prod}: expected exactly one .tab, found {stems}")
    stem = stems[0]
    if stem + ".lbl" not in sizes:
        raise SystemExit(f"{stem}: no .lbl in listing")
    print("\t".join([eid, dirs[eid], prod, str(int(sol)), ver, stem, str(sizes[stem + ".tab"]), str(sizes[stem + ".lbl"])]))
PY

while IFS=$'\t' read -r eid dir prod sol ver stem tabb lblb; do
  out="$WORK/labels/$stem.lbl"
  [[ -s "$out" ]] && continue
  curl -fsS --retry 5 --retry-delay 5 --max-time 300 -o "$out.part" "$BASE/data/$dir/level0/$stem.lbl"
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
print("\t".join(["ordinal", "eid", "eid_dir", "product", "sol", "version_id", "file_stem",
                 "experiment_description", "start_time", "stop_time", "file_records",
                 "tab_url", "tab_bytes", "lbl_url", "lbl_bytes", "lbl_sha256"]))
rows = [l.split("\t") for l in open(stems, encoding="ascii").read().splitlines()]
rows.sort(key=lambda r: r[0])
for i, (eid, d, prod, sol, ver, stem, tabb, lblb) in enumerate(rows, 1):
    raw = (ldir / f"{stem}.lbl").read_bytes()
    if len(raw) != int(lblb):
        raise SystemExit(f"{stem}: label size differs from listing")
    t = raw.decode("ascii")
    recs = int(kw(t, "FILE_RECORDS"))
    if kw(t, "RECORD_BYTES") != "65" or int(kw(t, "ROWS")) != recs - 1 or int(tabb) != recs * 65:
        raise SystemExit(f"{stem}: geometry mismatch")
    if kw(t, "PRODUCT_ID") != stem.upper() or kw(t, "MSL:SAM_EXPERIMENT_ID") != eid:
        raise SystemExit(f"{stem}: identity mismatch")
    names = [n.strip('"') for n in re.findall(r"^\s*NAME\s*=\s*(\"[^\"]*\"|\S+)", t, re.M)]
    if names != ["TIME", "DAC ID", "DAC VALUE", "PULSE COUNTER", "RF COUNTER"]:
        raise SystemExit(f"{stem}: columns {names}")
    url = f"{base}/data/{d}/level0/{stem}"
    print("\t".join([str(i), eid, d, prod, sol, ver, stem, kw(t, "MSL:SAM_EXPERIMENT_DESCRIPTION"),
                     kw(t, "START_TIME"), kw(t, "STOP_TIME"), str(recs),
                     url + ".tab", tabb, url + ".lbl", lblb, hashlib.sha256(raw).hexdigest()]))
PY

python3 -I - "$RECIPE_DIR/sources.tsv" <<'PY'
import collections, csv, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8", newline=""), delimiter="\t"))
print("products", len(rows))
print("by description", dict(collections.Counter(r["experiment_description"] for r in rows)))
print("by version", dict(collections.Counter(r["version_id"] for r in rows)))
print("tab bytes", sum(int(r["tab_bytes"]) for r in rows), "lbl bytes", sum(int(r["lbl_bytes"]) for r in rows),
      "records", sum(int(r["file_records"]) - 1 for r in rows))
PY
echo "sources.tsv sha256=$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)"
