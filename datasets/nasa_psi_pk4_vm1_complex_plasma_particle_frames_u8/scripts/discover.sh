#!/usr/bin/env bash
# Documents how scripts/selection.tsv was resolved (2026-12-25). Not called by
# download.sh. Lists s3://nasa-psi/pk4/ anonymously (ListObjectsV2, 62 pages,
# 61,592 keys), keeps the on-board VM1 recordings
#   pk4/pk4_cNN_*/CNN_RN_BRD_L0/Disk1/{Video,video}/VM1{_,-}AVI{_,-}*.avi
# (no .avi.md5 side files, no Ground_DATA downlink extracts, no BadFiles, no
# VM2/VM3), fetches the first 2,048 bytes of each (434 files) and keeps those
# whose avih/strf declare 1600x480, 8 bpp, BI_RGB (171 files, C03-C08).
# Observed geometry census of the 434 VM1 files: 1600x1200 @28 ms 228,
# 1600x480 @14 ms 171, 1600x600 @16 ms 30, 1600x267 @10 ms 4, one file with an
# all-zero header (C06_R3 VM1_AVI_190307_122157, 76 GB) that cannot be parsed.
# Output: $DATA_DIR/discover/<id>/selection.tsv (compare with scripts/selection.tsv).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_psi_pk4_vm1_complex_plasma_particle_frames_u8"
B="https://nasa-psi.s3.us-west-2.amazonaws.com"
OUT="$DATA_ROOT/discover/$DATASET_ID"
mkdir -p "$OUT/pages" "$OUT/heads"

tok=""; i=0
while :; do
  i=$((i + 1))
  if [ -z "$tok" ]; then
    curl -fsS --max-time 120 -o "$OUT/pages/p$i.xml" "$B/?list-type=2&prefix=pk4/"
  else
    curl -fsS --max-time 120 -o "$OUT/pages/p$i.xml" -G "$B/" --data-urlencode "list-type=2" \
      --data-urlencode "prefix=pk4/" --data-urlencode "continuation-token=$tok"
  fi
  tok="$(python3 -I -c 'import re,sys;m=re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>",open(sys.argv[1]).read());print(m.group(1) if m else "")' "$OUT/pages/p$i.xml")"
  [ -z "$tok" ] && break
done
echo "pages=$i"

python3 -I - "$OUT" <<'PY' > "$OUT/vm1.tsv"
import glob, html, re, sys
out = sys.argv[1]
pat = re.compile(r"^pk4/pk4_c0\d_[^/]+/C0\d_R\d_BRD_L0/Disk1/[Vv]ideo/VM1[-_]AVI[-_][^/]*\.avi$")
for f in sorted(glob.glob(out + "/pages/p*.xml"), key=lambda s: int(re.search(r"p(\d+)\.xml$", s).group(1))):
    for c in re.findall(r"<Contents>(.*?)</Contents>", open(f).read(), re.S):
        k = html.unescape(re.search(r"<Key>(.*?)</Key>", c).group(1))
        if not pat.match(k):
            continue
        s = re.search(r"<Size>(.*?)</Size>", c).group(1)
        e = html.unescape(re.search(r"<ETag>(.*?)</ETag>", c).group(1)).strip('"')
        lm = re.search(r"<LastModified>(.*?)</LastModified>", c).group(1)
        print("\t".join((k, s, e, lm)))
PY
echo "vm1_files=$(wc -l < "$OUT/vm1.tsv")"

n=0
while IFS=$'\t' read -r k s e lm; do
  n=$((n + 1))
  f="$OUT/heads/$(printf %04d $n).bin"
  [ -s "$f" ] || curl -fsS --retry 3 --max-time 60 -r 0-2047 -o "$f" "$B/$k"
done < "$OUT/vm1.tsv"

python3 -I - "$OUT" <<'PY'
import re, struct, sys
out = sys.argv[1]
rows = [l.rstrip("\n").split("\t") for l in open(out + "/vm1.tsv")]
sel = []
for i, (k, s, e, lm) in enumerate(rows, 1):
    d = open("%s/heads/%04d.bin" % (out, i), "rb").read()
    if d[:4] != b"RIFF" or d[8:12] != b"AVI ":
        print("unparseable header:", k)
        continue
    a = d.find(b"strf")
    _, w, h, _, bits, comp = struct.unpack_from("<IiiHHI", d, a + 8)
    if (w, h, bits, comp) == (1600, 480, 8, 0):
        m = re.search(r"/(C0\d)_(R\d)_BRD_L0/", k)
        sel.append((k.rsplit("/", 1)[1][:-4], m.group(1), m.group(2), k, s, e, lm))
sel.sort(key=lambda r: r[3])
with open(out + "/selection.tsv", "w") as o:
    o.write("clip_id\tcampaign\trun\tkey\tsize_bytes\tetag\tlast_modified\n")
    for r in sel:
        o.write("\t".join(r) + "\n")
print("selected_1600x480=%d" % len(sel))
PY
