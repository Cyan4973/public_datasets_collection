#!/usr/bin/env bash
# Documentation of how selection.tsv was resolved (not run by the pipeline).
# Paginates an anonymous S3 ListObjectsV2 of openneuro.org/ds000221/sub-, keeps
# every *_acq-GEfmap_run-*_phasediff.nii.gz key, and writes key/size/ETag rows.
# Usage: OUT=/tmp/somewhere bash discover.sh   (writes $OUT/selection.tsv)
set -euo pipefail

OUT="${OUT:-/tmp/autocollect/openneuro_ds000221_siemens_gre_fieldmap_phasediff_i16}"
PAGES="$OUT/list_pages"
mkdir -p "$PAGES"
rm -f "$PAGES"/page_*.xml

BASE="https://s3.amazonaws.com/openneuro.org"
next_marker=""
page=0
while :; do
  page=$((page + 1))
  url="$BASE?list-type=2&prefix=ds000221/sub-&max-keys=1000"
  if [[ -n "$next_marker" ]]; then
    enc="$(python3 -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$next_marker")"
    url="$url&continuation-token=$enc"
  fi
  f="$PAGES/page_$(printf %04d "$page").xml"
  curl -fsS --retry 5 --retry-all-errors --max-time 120 -o "$f" "$url"
  next_marker="$(python3 - "$f" <<'PY'
import sys, xml.etree.ElementTree as ET
ns = {"s": "http://s3.amazonaws.com/doc/2006-03-01/"}
root = ET.parse(sys.argv[1]).getroot()
t = root.find("s:NextContinuationToken", ns)
trunc = root.find("s:IsTruncated", ns).text == "true"
print(t.text if (trunc and t is not None) else "")
PY
)"
  [[ -n "$next_marker" ]] || break
done
echo "pages=$page"

python3 - "$PAGES" "$OUT/selection.tsv" <<'PY'
import re, sys, xml.etree.ElementTree as ET
from pathlib import Path
ns = {"s": "http://s3.amazonaws.com/doc/2006-03-01/"}
pat = re.compile(r"^ds000221/(sub-\d+)/(ses-\d+)/fmap/\1_\2_acq-GEfmap_run-(\d+)_phasediff\.nii\.gz$")
rows, other_phasediff, total_keys, sidecars = [], [], 0, {}
for p in sorted(Path(sys.argv[1]).glob("page_*.xml")):
    for c in ET.parse(p).getroot().findall("s:Contents", ns):
        total_keys += 1
        key = c.find("s:Key", ns).text
        if key.endswith("_phasediff.json"):
            sidecars[key] = (int(c.find("s:Size", ns).text), c.find("s:ETag", ns).text.strip('"'))
            continue
        if not key.endswith("phasediff.nii.gz"):
            continue
        m = pat.match(key)
        if not m:
            other_phasediff.append(key)
            continue
        etag = c.find("s:ETag", ns).text.strip('"')
        rows.append((key, int(c.find("s:Size", ns).text), etag,
                     c.find("s:LastModified", ns).text, m.group(1), m.group(2), m.group(3)))
rows.sort()
rows = [r + (r[0][:-len(".nii.gz")] + ".json",) for r in rows]
rows = [r + sidecars[r[7]] for r in rows]  # KeyError = missing sidecar
with open(sys.argv[2], "w") as fh:
    fh.write("key\tsize_bytes\tetag\tlast_modified\tsubject\tsession\trun\tjson_key\tjson_size_bytes\tjson_etag\n")
    for r in rows:
        fh.write("\t".join(map(str, r)) + "\n")
print(f"keys={total_keys} phasediff={len(rows)} unmatched_phasediff={len(other_phasediff)} "
      f"bytes={sum(r[1] for r in rows)} subjects={len({r[4] for r in rows})} "
      f"multipart_etags={sum('-' in r[2] for r in rows)}")
for k in other_phasediff[:20]:
    print("unmatched", k)
PY
