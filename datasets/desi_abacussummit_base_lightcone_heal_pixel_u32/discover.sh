#!/usr/bin/env bash
# Metadata-only discovery that produced sources.tsv (run by the recipe author,
# not part of the download/build path). For each of the 25 AbacusSummit base
# c000 boxes ph000..ph024 it reads the lightcones/heal/ directory listing,
# takes LightCone0_heal_Step${STEP}.asdf, records its listed size, HEAD
# Last-Modified, and range-fetches the first 16 KiB (ASDF YAML tree + 54-byte
# block header) to pin n (data.heal shape), the ASDF block MD5 (MD5 of the
# decoded uint32 array), allocated/used size, tree length and redshift.
#
# Usage: bash discover.sh > sources.tsv      (STEP defaults to 0440)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HELPER="$RECIPE_DIR/scripts/abacus_heal.py"
STEP="${STEP:-0440}"
BASE="https://data.desi.lbl.gov/public/cosmosim/AbacusSummit"
UA="openzl-public-datasets-abacussummit/1.0"
TMP="$(mktemp -d /tmp/abacus_heal_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

printf 'box\turl\tfile_bytes\tlast_modified\ttree_bytes\tn_values\tallocated_size\tused_size\tblock_md5\tfull_step\tredshift\tscale_factor\n'
for i in $(seq 0 24); do
  box="$(printf 'AbacusSummit_base_c000_ph%03d' "$i")"
  dir="$BASE/$box/lightcones/heal/"
  name="LightCone0_heal_Step${STEP}.asdf"
  curl -fsS --max-time 120 --user-agent "$UA" -o "$TMP/listing.html" "$dir"
  listed="$(grep -o "${name}</a> *[^ ]* [^ ]* *[0-9]*" "$TMP/listing.html" | awk '{print $NF}')"
  [ -n "$listed" ] || { echo "FATAL: $name not listed for $box" >&2; exit 1; }
  url="$dir$name"
  head="$(curl -fsSIL --max-time 60 --user-agent "$UA" "$url" | tr -d '\r')"
  len="$(printf '%s\n' "$head" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
  lm="$(printf '%s\n' "$head" | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
  [ "$len" = "$listed" ] || { echo "FATAL: $box HEAD length $len != listed $listed" >&2; exit 1; }
  curl -fsS --max-time 60 --user-agent "$UA" -r 0-16383 -o "$TMP/head.bin" "$url"
  python3 -I -B "$HELPER" inspect "$TMP/head.bin" | python3 -I -c '
import json, sys
d = json.load(sys.stdin)
box, url, size, lm, step = sys.argv[1:6]
a = d["arrays"]["heal"]; b = d["block"]; h = d["header"]
assert list(d["arrays"]) == ["heal"] and a["datatype"] == "uint32" and a["byteorder"] == "little" and a["source"] == 0
assert b["compression"] == "blsc" and b["data_size"] == 4 * a["shape"][0]
assert h["SimName"] == box and int(h["FullStepNumber"]) == int(step)
assert h["BoxSizeHMpc"] == "2000.0" and h["ppd"] == "6912.0"
print("\t".join(str(x) for x in (box, url, size, lm, d["tree_bytes"], a["shape"][0], b["allocated_size"],
                                 b["used_size"], b["checksum"], h["FullStepNumber"], h["Redshift"], h["ScaleFactor"])))
' "$box" "$url" "$listed" "$lm" "$STEP"
done
