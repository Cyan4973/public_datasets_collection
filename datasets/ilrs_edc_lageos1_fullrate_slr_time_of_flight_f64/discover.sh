#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved (2026-11-30).  Fetches the EDC
# LAGEOS-1 full-rate CRD v1 listing for YEAR (default 2021; HTML table rendered
# server-side with href/size/date cells) and prints the daily
# lageos1_YYYYMMDD.frd.gz rows as file_name<TAB>size_bytes<TAB>listing_mtime.
# The 12 monthly aggregates lageos1_YYYYMM.frd.gz duplicate the dailies and are
# excluded, as is lageos1_20210912.frd.gz (a CHAL pass labelled lageos1
# with 0.13 s times of flight, i.e. another target).  2021 is used because EDC fr_crd is EDC's only full-rate archive
# for that year (fr_crd_v2/lageos1/ starts in August 2022; in 2023 most
# stations had migrated there, leaving fr_crd incomplete).
# Usage: bash discover.sh [YEAR] > /tmp/sources.tsv   (writes nothing in the repo)
set -euo pipefail
YEAR="${1:-2021}"
curl --fail --silent --show-error --location --max-time 180 \
  "https://edc.dgfi.tum.de/pub/slr/data/fr_crd/lageos1/$YEAR/" |
YEAR="$YEAR" python3 -c '
import os, re, sys
year = os.environ["YEAR"]
t = sys.stdin.read()
rows = re.findall(r"href=.[^\x27]*/([^\x27/]+).>[^<]+</a></td>\s*<td[^>]*>(\d+)</td>\s*<td[^>]*>[^<]*</td>\s*<td[^>]*>[^<]*</td>\s*<td[^>]*>([^<]+)</td>", t)
print("file_name\tsize_bytes\tlisting_mtime")
for name, size, mtime in sorted(rows):
    if name == "lageos1_20210912.frd.gz":
        continue  # mislabelled CHAL pass with TOF 0.13 s; see EXCLUDED in scripts/crd.py
    if re.fullmatch(rf"lageos1_{year}\d{{4}}\.frd\.gz", name):
        print(f"{name}\t{size}\t{mtime}")
'
