#!/usr/bin/env bash
# Documents how scripts/pins.tsv was resolved (run 2026-12-22). Not part of
# the download/build path. Prints a pins table to stdout from:
#   * the OpenNeuro S3 ListObjectsV2 listing of ds003397/sourcedata/
#     (listmode .bf size + multipart ETag, .dcm/.json size + MD5 ETag);
#   * the 'group' column of ds003397/participants.tsv (B = bolus,
#     I = constant infusion, BI = bolus + infusion); no other column is used.
# Compare its output with scripts/pins.tsv to detect upstream changes.
set -euo pipefail
BASE="https://s3.amazonaws.com/openneuro.org"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
curl -fsS --max-time 120 "$BASE?list-type=2&prefix=ds003397/sourcedata/" -o "$TMP/list.xml"
curl -fsS --max-time 120 "$BASE/ds003397/participants.tsv" -o "$TMP/participants.tsv"
python3 -I -B - "$TMP/list.xml" "$TMP/participants.tsv" <<'EOF'
import re, sys
t = open(sys.argv[1]).read()
if "<IsTruncated>false</IsTruncated>" not in t:
    sys.exit("listing truncated; paginate with continuation-token")
objs = {k: (int(s), e.replace("&quot;", "")) for k, e, s in
        re.findall(r"<Key>(.*?)</Key><LastModified>.*?</LastModified><ETag>(.*?)</ETag><Size>(\d+)</Size>", t)}
lines = open(sys.argv[2]).read().splitlines()
hdr = lines[0].split("\t")
gi = hdr.index("group")
group = {l.split("\t")[0]: l.split("\t")[gi] for l in lines[1:] if l.strip()}
print("# subject\tgroup\tbf_size\tbf_etag\tdcm_size\tdcm_md5\tjson_size\tjson_md5")
for k in sorted(objs):
    m = re.fullmatch(r"ds003397/sourcedata/(sub-\d+)/pet/\1_run-001_listmode\.bf", k)
    if not m:
        continue
    s = m.group(1)
    base = k[:-3]
    bf, dcm = objs[k], objs[base + ".dcm"]
    js = objs.get(base + ".json", (0, "-"))
    print("\t".join([s, group[s], str(bf[0]), bf[1], str(dcm[0]), dcm[1], str(js[0]), js[1]]))
EOF
