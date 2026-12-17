#!/usr/bin/env bash
# Documents how scripts/summaries.tsv was resolved (download.sh does not run it).
# It lists the UCSC HPRC Year-3 R10.4.1 ONT submission with anonymous S3
# ListObjectsV2 (paginated) and keeps only the
# *_dorado0.9.1_sup5.0.0_5mCG_5hmCG_summary.txt.gz per-flowcell dorado
# sequencing summaries. The dorado0.9.5 and dorado1.1.1 re-basecalls are excluded.
# It pins the first such key per individual in sorted key order (always a
# flowcell "_1_" file), then keeps every 3rd individual of the 66 in sorted ID
# order (positions 0,3,...,63, giving 22 individuals). Each summary and its
# *_summary_stats.txt sidecar are recorded with full size and S3 ETag.
#   usage: bash discover.sh > scripts/summaries.tsv
set -euo pipefail
BUCKET_URL="https://human-pangenomics.s3.us-west-2.amazonaws.com"
PREFIX="submissions/9C2CC113-CBD3-47C7-B741-37550879BA49--UCSC_HPRC_NANOPORE_YEAR3_R10/"
TMP="$(mktemp -d /tmp/hprc_ont_summary_discover.XXXXXX)"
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
items = {}
for path in sys.argv[2:]:
    text = open(path, encoding="utf-8").read()
    for block in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
        key = html.unescape(re.search(r"<Key>(.*?)</Key>", block).group(1))
        etag = html.unescape(re.search(r"<ETag>(.*?)</ETag>", block).group(1)).strip('"')
        size = int(re.search(r"<Size>(\d+)</Size>", block).group(1))
        items[key[len(prefix):]] = (size, etag)
pat = re.compile(r"^([A-Z]{2}\d{5})/sup5\.0\.0_5mCG_5hmCG/(\d\d_\d\d_\d\d_R1041_UL_HPRC_\1_(\d)_dorado0\.9\.1_sup5\.0\.0_5mCG_5hmCG)_summary\.txt\.gz$")
first = {}
n_summaries = 0
for key in sorted(items):
    m = pat.match(key)
    if m:
        n_summaries += 1
        first.setdefault(m.group(1), (key, m.group(2), m.group(3)))
individuals = sorted(first)
selected = individuals[::3]
print("ordinal\tindividual\trun\tkey\tsize_bytes\tetag\tstats_key\tstats_size_bytes\tstats_etag")
for n, ind in enumerate(selected, 1):
    key, run, fc = first[ind]
    assert fc == "1", (ind, key)
    size, etag = items[key]
    skey = key[: -len("_summary.txt.gz")] + "_summary_stats.txt"
    ssize, setag = items[skey]
    print(f"{n:02d}\t{ind}\t{run}\t{key}\t{size}\t{etag}\t{skey}\t{ssize}\t{setag}")
print(f"# {len(items)} keys listed, {n_summaries} dorado0.9.1 summaries, {len(individuals)} individuals, {len(selected)} pinned", file=sys.stderr)
PY
rm -rf "$TMP"
