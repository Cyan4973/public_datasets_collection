#!/usr/bin/env bash
# Documents how scripts/bams.tsv was resolved (not run by download.sh).
# Lists the UCSC HPRC Year-1 ONT R10.4.1 Fiber-seq submission with anonymous
# S3 ListObjectsV2 (paginated) and keeps every BAM directly under
# <individual>/dorado1.0.0_sup5.2.0_6mA/ (dorado 1.0.0, sup@v5.2.0 + 6mA@v1,
# 6mA-only, unaligned). Excluded: the dorado0.8.1 and dorado1.1.1 combined
# 5mCG_5hmCG_6mA re-basecalls, the dorado1.4.0 runs, the aligned
# dorado1.0.0_supv5.2.0_6mA_GRCh38 and *_chromatin_stenciling_6mA_GRCh38
# directories, and the top-level / basecalled/ BAMs. Each key is pinned with
# its full size and S3 ETag, because the submission is still growing.
#   usage: bash discover.sh > scripts/bams.tsv
set -euo pipefail
BUCKET_URL="https://human-pangenomics.s3.us-west-2.amazonaws.com"
PREFIX="submissions/5ECA1D3E-1C37-44B7-BA20-576417F786F0--UCSC_HPRC_ONT_YEAR1_FIBERSEQ/"
TMP="$(mktemp -d /tmp/hprc_fiberseq_6ma_discover.XXXXXX)"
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
pat = re.compile(
    r"^((?:HG|NA)\d{5})/dorado1\.0\.0_sup5\.2\.0_6mA/"
    r"(\d\d_\d\d_\d\d_R1041_(?:UL_HPRCFiberSeq|FiberSeq_HPRC)_\1(?:_(\d))?)_dorado1\.0\.0_sup5\.2\.0_6mA\.bam$"
)
rows = []
for key, size, etag in items:
    rel = key[len(prefix):]
    if "/dorado1.0.0_sup5.2.0_6mA/" in rel and rel.endswith(".bam"):
        m = pat.match(rel)
        if not m:
            raise SystemExit(f"unexpected key shape in the 6mA directory: {rel}")
        rows.append((m.group(1), m.group(3) or "0", m.group(2), rel, size, etag))
rows.sort()
print("ordinal\tindividual\tflowcell\trun\tkey\tsize_bytes\tetag")
for n, (ind, fc, run, rel, size, etag) in enumerate(rows, 1):
    print(f"{n:02d}\t{ind}\t{fc}\t{run}\t{rel}\t{size}\t{etag}")
print(f"# {len(items)} keys listed, {len(rows)} dorado1.0.0_sup5.2.0_6mA BAMs, "
      f"{len({r[0] for r in rows})} individuals, {sum(r[4] for r in rows)} bytes", file=sys.stderr)
PY
rm -rf "$TMP"
