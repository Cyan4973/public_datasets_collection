#!/usr/bin/env bash
# Documents how volumes.tsv was resolved (run on 2026-11-29). Not needed for
# download/build: the selection is pinned in volumes.tsv.
#
# 1. Anonymous S3 ListObjectsV2 of the unidata-nexrad-level2 bucket for
#    prefix 2024/07/08/KHGX/ (255 keys, not truncated).
# 2. Keep complete Archive-II volumes (suffix _V06; *_MDM metadata files are
#    excluded) whose scan-start time lies in 08:47:42..16:01:39 UTC: the first
#    full VCP 212 volume after the radar switched from VCP 112 at 08:42 UTC
#    (Beryl landfall ~09:00 UTC, core over Houston through the morning)
#    through mid-afternoon. A one-time range probe of each volume's first LDM
#    record confirmed RDA message 5 reports VCP 212 with 23 elevation cuts for
#    every volume in this window (08:42:32 is a 19-cut partial; earlier
#    volumes are VCP 112).
# 3. Take every second volume of that window (65 volumes -> 33), i.e. about
#    14 minutes apart, so neighbouring samples are not consecutive scans.
#
# Prints the candidate table to stdout; it does not overwrite volumes.tsv.
set -euo pipefail
LIST_URL="https://unidata-nexrad-level2.s3.amazonaws.com/?list-type=2&prefix=2024/07/08/KHGX/"
tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
curl -fsS --max-time 120 -o "$tmp" "$LIST_URL"
python3 -I - "$tmp" <<'PY'
import sys
import xml.etree.ElementTree as ET

ns = {"s": "http://s3.amazonaws.com/doc/2006-03-01/"}
root = ET.parse(sys.argv[1]).getroot()
if root.findtext("s:IsTruncated", namespaces=ns) != "false":
    raise SystemExit("listing truncated; paginate with continuation-token")
rows = []
for item in root.findall("s:Contents", ns):
    key = item.findtext("s:Key", namespaces=ns)
    if not key.endswith("_V06"):
        continue
    hhmmss = key.rsplit("_", 2)[1]
    if "084742" <= hhmmss <= "160139":
        rows.append((key, item.findtext("s:Size", namespaces=ns), item.findtext("s:ETag", namespaces=ns).strip('"')))
rows.sort()
print("# key\tsize_bytes\ts3_etag_multipart_8MiB")
for i, row in enumerate(rows):
    if i % 2 == 0:
        print("\t".join(row))
PY
