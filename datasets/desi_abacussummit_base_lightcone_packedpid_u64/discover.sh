#!/usr/bin/env bash
# Metadata-only discovery that produced sources.tsv (run by the recipe author,
# not part of the download/build path). For each of the 25 AbacusSummit base
# c000 boxes ph000..ph024 it reads the lightcones/pid/ directory listing and
# the publisher's lightcones/pid/checksums.crc32 (POSIX `cksum` CRC + byte
# length per file), takes LightCone0_pid_Step${STEP}.asdf, records its listed
# size, HEAD Last-Modified and publisher CRC, and range-fetches the first
# 16 KiB (ASDF YAML tree + 54-byte block header) to pin N (data.packedpid
# shape [N]), the ASDF block MD5 (MD5 of the decoded uint64[N] array),
# allocated/used size, tree length, redshift and light-cone coordinate
# distance, and to confirm FullStepNumber, ppd = 6912 and datatype uint64.
#
# Usage: bash discover.sh > sources.tsv      (STEP defaults to 460)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HELPER="$RECIPE_DIR/scripts/abacus_pid.py"
STEP="${STEP:-460}"
STEP4="$(printf '%04d' "$STEP")"
BASE="https://data.desi.lbl.gov/public/cosmosim/AbacusSummit"
UA="openzl-public-datasets-abacussummit/1.0"
TMP="$(mktemp -d /tmp/abacus_pid_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

printf 'box\turl\tfile_bytes\tlast_modified\tpublisher_cksum\ttree_bytes\tn_values\tallocated_size\tused_size\tblock_md5\tfull_step\tredshift\tscale_factor\tcoordinate_distance_hmpc\n'
for i in $(seq 0 24); do
  box="$(printf 'AbacusSummit_base_c000_ph%03d' "$i")"
  dir="$BASE/$box/lightcones/pid/"
  name="LightCone0_pid_Step${STEP4}.asdf"
  curl -fsS --max-time 120 --user-agent "$UA" -o "$TMP/listing.html" "$dir"
  curl -fsS --max-time 120 --user-agent "$UA" -o "$TMP/checksums.crc32" "${dir}checksums.crc32"
  listed="$(grep -o "${name}</a> *[^ ]* [^ ]* *[0-9]*" "$TMP/listing.html" | awk '{print $NF}')"
  [ -n "$listed" ] || { echo "FATAL: $name not listed for $box" >&2; exit 1; }
  # entries are 'crc bytes name' with name either bare or an absolute GPFS path
  crc_line="$(awk -v n="$name" '{k=split($3, p, "/")} p[k]==n' "$TMP/checksums.crc32")"
  crc="$(printf '%s\n' "$crc_line" | awk '{print $1}')"
  crc_len="$(printf '%s\n' "$crc_line" | awk '{print $2}')"
  [ -n "$crc" ] && [ "$(printf '%s\n' "$crc_line" | wc -l)" = 1 ] && [ "$crc_len" = "$listed" ] || { echo "FATAL: $box checksums.crc32 entry '$crc_line' vs listed $listed" >&2; exit 1; }
  url="$dir$name"
  head="$(curl -fsSIL --max-time 60 --user-agent "$UA" "$url" | tr -d '\r')"
  len="$(printf '%s\n' "$head" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
  lm="$(printf '%s\n' "$head" | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
  [ "$len" = "$listed" ] || { echo "FATAL: $box HEAD length $len != listed $listed" >&2; exit 1; }
  curl -fsS --max-time 60 --user-agent "$UA" -r 0-16383 -o "$TMP/head.bin" "$url"
  python3 -I -B "$HELPER" inspect "$TMP/head.bin" | python3 -I -c '
import json, sys
d = json.load(sys.stdin)
box, url, size, lm, crc, step = sys.argv[1:7]
a = d["arrays"]["packedpid"]; b = d["block"]; h = d["header"]
assert list(d["arrays"]) == ["packedpid"] and d["ndarray_tags"] == 1
assert a["datatype"] == "uint64" and a["byteorder"] == "little" and a["source"] == 0
assert len(a["shape"]) == 1
assert b["compression"] == "blsc" and b["data_size"] == 8 * a["shape"][0]
assert h["SimName"] == box and int(h["FullStepNumber"]) == int(step) and h["OutputType"] == "LightCone"
assert h["BoxSizeHMpc"] == "2000.0" and h["ppd"] == "6912.0"
assert h["ParticleSubsampleA"] == "0.03" and h["ParticleSubsampleB"] == "0.07"
print("\t".join(str(x) for x in (box, url, size, lm, crc, d["tree_bytes"], a["shape"][0], b["allocated_size"],
                                 b["used_size"], b["checksum"], h["FullStepNumber"], h["Redshift"],
                                 h["ScaleFactor"], h["CoordinateDistanceHMpc"])))
' "$box" "$url" "$listed" "$lm" "$crc" "$STEP"
done
