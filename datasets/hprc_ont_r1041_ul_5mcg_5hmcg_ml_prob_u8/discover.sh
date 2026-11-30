#!/usr/bin/env bash
# Documents how scripts/bams.tsv was resolved (not run by download.sh).
# Lists the UCSC HPRC Year-3 R10.4.1 ONT submission with anonymous S3
# ListObjectsV2 (paginated), keeps the dorado0.9.1_sup5.0.0_5mCG_5hmCG BAMs
# (excludes the dorado0.9.5 and dorado1.1.1 re-basecalls) and pins the first
# such key per individual in listing order (always a flowcell "_1_" file),
# with its full size and S3 ETag.
#   usage: bash discover.sh > scripts/bams.tsv
set -euo pipefail
BUCKET_URL="https://human-pangenomics.s3.us-west-2.amazonaws.com"
PREFIX="submissions/9C2CC113-CBD3-47C7-B741-37550879BA49--UCSC_HPRC_NANOPORE_YEAR3_R10/"
TMP="$(mktemp -d /tmp/hprc_ont_discover.XXXXXX)"
next_marker=""
i=0
while :; do
  i=$((i + 1))
  args=(--data-urlencode "list-type=2" --data-urlencode "prefix=$PREFIX")
  [[ -n "$next_marker" ]] && args+=(--data-urlencode "continuation-token=$next_marker")
  curl -fsS --retry 5 --max-time 120 -G "$BUCKET_URL/" "${args[@]}" -o "$TMP/list_$(printf %03d $i).xml"
  next_marker="$(python3 -I -c 'import re,sys; m=re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>", open(sys.argv[1]).read()); print(m.group(1) if m else "")' "$TMP/list_$(printf %03d $i).xml")"
  [[ -z "$next_marker" ]] && break
done
python3 -I - "$PREFIX" "$TMP"/list_*.xml <<'PY'
import html, re, sys
prefix = sys.argv[1]
items = []
for path in sys.argv[2:]:
    text = open(path, encoding="utf-8").read()
    for block in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
        key = html.unescape(re.search(r"<Key>(.*?)</Key>", block).group(1))
        etag = html.unescape(re.search(r"<ETag>(.*?)</ETag>", block).group(1)).strip('"')
        size = int(re.search(r"<Size>(\d+)</Size>", block).group(1))
        items.append((key, size, etag))
pat = re.compile(r"^([A-Z]{2}\d{5})/sup5\.0\.0_5mCG_5hmCG/(\d\d_\d\d_\d\d_R1041_UL_HPRC_\1_(\d)_dorado0\.9\.1_sup5\.0\.0_5mCG_5hmCG)\.bam$")
first = {}
for key, size, etag in items:
    m = pat.match(key[len(prefix):])
    if m and m.group(1) not in first:
        first[m.group(1)] = (key[len(prefix):], m.group(2), m.group(3), size, etag)
print("ordinal\tindividual\trun\tkey\tsize_bytes\tetag")
for n, ind in enumerate(sorted(first), 1):
    key, run, fc, size, etag = first[ind]
    assert fc == "1", (ind, key)
    print(f"{n:02d}\t{ind}\t{run}\t{key}\t{size}\t{etag}")
print(f"# {len(items)} keys listed, {len(first)} individuals pinned", file=sys.stderr)
PY
rm -rf "$TMP"
