#!/usr/bin/env bash
# Documents how scripts/selection.tsv was resolved (metadata-only probes).
#
# Fetches the S-BIAD2418 study JSON, FLIM/file_list1.json, the LAS X
# properties XML of every CORE raw TIFF, and for regime-eligible files the
# 8-byte TIFF header, the IFD tail and the HTTP ETag. Applies the selection
# rule and prints a selection TSV to stdout. Never fetches pixel planes.
#
# Usage: DATA_DIR=/tmp/somewhere bash discover.sh > scripts/selection.tsv
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="bia_sbiad2418_falcon_flim_lifetime_u16"
WORK="$DATA_DIR/discover/$DATASET_ID"
BASE="https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/418/S-BIAD2418"
CURL=(curl -fsS -L --retry 10 --retry-delay 3 --retry-all-errors --max-time 300)
mkdir -p "$WORK/xml" "$WORK/tiff"

[ -s "$WORK/study.json" ] || "${CURL[@]}" -o "$WORK/study.json" "$BASE/S-BIAD2418.json"
[ -s "$WORK/file_list1.json" ] || "${CURL[@]}" -o "$WORK/file_list1.json" "$BASE/Files/FLIM/file_list1.json"
python3 -I "$SCRIPT_DIR/scripts/fetch_helpers.py" study "$WORK/study.json" >&2

# CORE raw TIFFs and their properties XML paths (matched on the LEAP id).
python3 -I - "$WORK/file_list1.json" > "$WORK/cores.tsv" <<'PY'
import json, sys
entries = json.load(open(sys.argv[1], encoding="utf-8"))
xml = {}
for item in entries:
    p = item["path"]
    if p.startswith("FLIM/metadata/") and p.endswith("_properties.xml"):
        xml.setdefault(p.split("/")[-1].split("_")[0], (p, item["size"]))
for item in sorted(entries, key=lambda x: x["path"]):
    p = item["path"]
    if not p.startswith("FLIM/raw/"):
        continue
    a = {x.get("name"): x.get("value") for x in item.get("attributes", [])}
    leap = a.get("ID")
    if a.get("Sample Type (CORE/RESECTION)") != "CORE" or leap not in xml:
        continue
    print("\t".join([p.split("/")[-1], leap, "CORE", str(a.get("Outcome (RESPONDER, NON-RESPONDER)")),
                     str(item["size"]), xml[leap][0], str(xml[leap][1])]))
PY

: > "$WORK/eligible.tsv"
while IFS=$'\t' read -r -u 3 name leap stype outcome size xmlpath xmlsize; do
  xf="$WORK/xml/$(basename "$xmlpath")"
  [ -s "$xf" ] || "${CURL[@]}" -o "$xf" "$BASE/Files/$xmlpath"
  hf="$WORK/tiff/$name.header"
  [ -s "$hf" ] || "${CURL[@]}" -r 0-7 -o "$hf" "$BASE/Files/FLIM/raw/$name"
  ifd0="$(python3 -I -c 'import struct,sys;print(struct.unpack("<I",open(sys.argv[1],"rb").read()[4:8])[0])' "$hf")"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$name" "$leap" "$stype" "$outcome" "$size" "$xmlpath" "$xmlsize" "$ifd0" >> "$WORK/eligible.tsv"
done 3< "$WORK/cores.tsv"

# Regime + size filter and every-2nd-by-name pick (decided from XML + header-derived plane size).
python3 -I - "$SCRIPT_DIR/scripts" "$WORK" > "$WORK/picked.tsv" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
from fetch_helpers import REGIME, LIFETIME_REGIME, xml_regime
work = sys.argv[2]
MAX_PLANE = 80 * 2**20
rows = []
for line in open(f"{work}/eligible.tsv", encoding="utf-8"):
    name, leap, stype, outcome, size, xmlpath, xmlsize, ifd0 = line.rstrip("\n").split("\t")
    reg = xml_regime(open(f"{work}/xml/{xmlpath.split('/')[-1]}", "rb").read().decode("utf-8", "replace"))
    if any(reg[k] != v for k, v in {**REGIME, **LIFETIME_REGIME}.items()):
        continue
    plane = (int(ifd0) - 8) // 2  # IFD0 directly follows the two planes in every S-BIAD2418 TIFF
    if plane > MAX_PLANE:
        continue
    rows.append((name, leap, stype, outcome, size, xmlpath, xmlsize, ifd0))
print(f"regime_and_size_eligible={len(rows)}", file=sys.stderr)
for row in rows[0::2]:
    print("\t".join(row))
PY

printf '#%s\n' "selection: STELLARIS 8 / LAS X 4.4.0.24861 / 10x / FrameRepetitions=5 / MaximumPhotonCounts=100 CORE TIFFs, lifetime plane <= 80 MiB, sorted by name, every 2nd starting at the first"
printf 'file_name\tleap_id\tsample_type\toutcome\tfile_size\tetag\twidth\theight\tifd0_offset\ttail_sha256\txml_path\txml_size\txml_sha256\tplane1_offset\tplane_bytes\tplane_sha256\n'
while IFS=$'\t' read -r -u 3 name leap stype outcome size xmlpath xmlsize ifd0; do
  tf="$WORK/tiff/$name.tail"
  [ "$(stat -c %s "$tf" 2>/dev/null || echo 0)" = "$((size - ifd0))" ] || "${CURL[@]}" -r "$ifd0-$((size - 1))" -o "$tf" "$BASE/Files/FLIM/raw/$name"
  etag="$("${CURL[@]}" -I "$BASE/Files/FLIM/raw/$name" | tr -d '\r' | sed -n 's/^[Ee][Tt][Aa][Gg]: *"\{0,1\}\([^"]*\)"\{0,1\}$/\1/p' | tail -n 1)"
  layout="$(python3 -I "$SCRIPT_DIR/scripts/tiff_layout.py" "$WORK/tiff/$name.header" "$tf" "$ifd0" "$size")"
  read -r width height p1 pb < <(python3 -I -c 'import json,sys;d=json.loads(sys.argv[1]);print(d["width"],d["height"],d["plane1_offset"],d["plane_bytes"])' "$layout")
  xf="$WORK/xml/$(basename "$xmlpath")"
  python3 -I "$SCRIPT_DIR/scripts/fetch_helpers.py" xml "$xf" "$xmlsize" "$(sha256sum "$xf" | cut -d' ' -f1)" "$width" "$height" >&2
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$name" "$leap" "$stype" "$outcome" "$size" "$etag" \
    "$width" "$height" "$ifd0" "$(sha256sum "$tf" | cut -d' ' -f1)" "$xmlpath" "$xmlsize" "$(sha256sum "$xf" | cut -d' ' -f1)" "$p1" "$pb" "-"
done 3< "$WORK/picked.tsv"
