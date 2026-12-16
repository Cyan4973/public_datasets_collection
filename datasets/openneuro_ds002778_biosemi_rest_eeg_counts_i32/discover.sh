#!/usr/bin/env bash
# Metadata-only reproduction of selection.tsv: list S3 object versions under
# ds002778/, fetch only the 10,752-byte header of every *.bdf with a range
# GET, and classify each recording as a native BioSemi 24-bit file (keep) or
# a 16-bit re-export (exclude). Never fetches signal data. Output goes to
# $DATA_DIR/logs/<id>/discover/selection.discovered.tsv for diffing against
# the committed selection.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="openneuro_ds002778_biosemi_rest_eeg_counts_i32"
OUT="$DATA_ROOT/logs/$DATASET_ID/discover"
BASE_URL="https://s3.amazonaws.com/openneuro.org"
mkdir -p "$OUT/headers"

curl -fsS --max-time 120 "$BASE_URL?versions&prefix=ds002778/" -o "$OUT/versions.xml"
python3 -I - "$OUT/versions.xml" > "$OUT/bdf_versions.tsv" <<'EOF'
import re, sys
s = open(sys.argv[1], encoding="utf-8").read()
if "<IsTruncated>false</IsTruncated>" not in s:
    raise SystemExit("version listing truncated")
pat = (r"<Version><Key>([^<]*\.bdf)</Key><VersionId>([^<]*)</VersionId><IsLatest>true</IsLatest>"
       r"<LastModified>[^<]*</LastModified><ETag>&quot;([0-9a-f]{32})&quot;</ETag><Size>(\d+)</Size>")
for key, vid, md5, size in sorted(re.findall(pat, s)):
    print(key, vid, size, md5, sep="\t")
EOF
while IFS=$'\t' read -r key vid size md5; do
  curl -fsS --max-time 120 --range 0-10751 -o "$OUT/headers/${key##*/}" "$BASE_URL/$key?versionId=$vid"
done < "$OUT/bdf_versions.tsv"

python3 -I - "$OUT" "$RECIPE_DIR/scripts" > "$OUT/selection.discovered.tsv" <<'EOF'
import re, sys
from pathlib import Path
out, scripts = Path(sys.argv[1]), sys.argv[2]
sys.path.append(scripts)
import biosemi_bdf as b
print("subject\tsession\tkey\tversion_id\tsize_bytes\tmd5\tn_records\tdecision")
for line in (out / "bdf_versions.tsv").read_text().splitlines():
    key, vid, size, md5 = line.split("\t")
    h = (out / "headers" / key.rsplit("/", 1)[1]).read_bytes()
    nrec = int(h[236:244])
    m = re.match(r"ds002778/(sub-[a-z]+\d+)/(ses-[a-z]+)/eeg/", key)
    try:
        b.check_header(h, None, int(size))
        decision = "keep"
    except b.LayoutError as exc:
        p = b.parse_header(h)
        if p["version"] == "" and set(p["dig_min"]) == {"-32768"}:
            decision = "exclude_16bit_reexport"
        else:
            raise SystemExit(f"{key}: unexpected layout {exc}")
    print(m.group(1), m.group(2), key, vid, size, md5, nrec, decision, sep="\t")
EOF
if diff -q "$OUT/selection.discovered.tsv" "$RECIPE_DIR/selection.tsv" >/dev/null; then
  echo "discover: selection.tsv reproduced exactly"
else
  echo "discover: selection differs; see $OUT/selection.discovered.tsv" >&2
  diff "$OUT/selection.discovered.tsv" "$RECIPE_DIR/selection.tsv" >&2 || true
  exit 1
fi
