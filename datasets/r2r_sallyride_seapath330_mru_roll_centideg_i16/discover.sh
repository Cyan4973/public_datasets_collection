#!/usr/bin/env bash
# Documentation of how sources.tsv and members.tsv were resolved (2026-12-22).
# Not part of the download/build path. Uses only small metadata requests:
#   * the R2R fileset API listing for device_type=ins (one JSON page, ~8 MB)
#   * HEAD of each selected bag (Content-Length of the Globus tar.gz)
#   * a 64 KiB range GET of each bag prefix, gunzipped partially to read
#     bag-info.txt (license, device, Payload-Oxum) and file-info.txt
#     (per-member size + md5)
# Output goes to a scratch directory, then scripts/discover_parse.py writes
# sources.tsv / members.tsv into the recipe.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRATCH="${SCRATCH:-/tmp/autocollect/r2r_sallyride_seapath330_mru_roll_centideg_i16/discover}"
mkdir -p "$SCRATCH"
UA="openzl-public-datasets-r2r-seapath-discover/1.0"

# Pinned cruise selection: long at-sea legs spread over the NE Pacific
# (OOI Papa, Station Papa, EXPORTS, WA shelf), California Current, eastern
# tropical Pacific, western Pacific / Philippine Sea, and Indian Ocean
# (Bay of Bengal) to span a range of sea states.
CRUISES="SR1709 SR1710 SR1805 SR1811 SR1812 SR1906 SR1908 SR1911 SR1912 SR1913 SR1917 SR2009 SR2113 SR2114 SR2205 SR2302 SR2303"

curl -sS --fail --max-time 300 -A "$UA" -o "$SCRATCH/ins.json" \
  "https://service.rvdata.us/api/fileset/?device_type=ins"

python3 -I - "$SCRATCH/ins.json" $CRUISES > "$SCRATCH/selected.tsv" <<'EOF'
import json, sys
recs = json.load(open(sys.argv[1]))["data"]
want = sys.argv[2:]
for c in want:
    rows = [r for r in recs if r["cruise_id"] == c and r["vessel_name"].startswith("Sally Ride")
            and r["make_model_name"] == "Kongsberg Seapath 330+ [MRU]"]
    assert len(rows) == 1, (c, len(rows))
    r = rows[0]
    print("\t".join(str(x).replace("\n", " ").replace("\t", " ").strip() for x in (
        r["cruise_id"], r["fileset_id"], r["files"], r["total_bytes"], r["make_model_name"], r["format_name"],
        r["cruise_name"], r["depart_date"], r["arrive_date"], r["depart_port_fullname"], r["arrive_port_fullname"],
        r["fileset_doi"], r["download_url"])))
EOF

while IFS=$'\t' read -r cruise fileset _rest; do
  url="https://service.rvdata.us/data/cruise/$cruise/fileset/$fileset"
  curl -sS --fail -L -I --max-time 60 -A "$UA" "$url" > "$SCRATCH/${cruise}.head"
  curl -sS --fail -L --max-time 120 -A "$UA" -r 0-65535 -o "$SCRATCH/${cruise}.prefix" "$url"
done < "$SCRATCH/selected.tsv"

python3 -I "$RECIPE_DIR/scripts/discover_parse.py" "$SCRATCH" "$RECIPE_DIR"
