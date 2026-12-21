#!/usr/bin/env bash
# Re-derive selection.tsv from the public OpenNeuro S3 bucket (documentation
# aid; not run by the pipeline). Lists object versions of every subject's
# eeg/ directory, takes the latest eegfmriNF vhdr/vmrk/eeg triplet, fetches
# the small vmrk files, and recomputes the R128 facts. Writes the result to
# $DATA_DIR/logs/<id>/selection.discovered.tsv and diffs it with selection.tsv.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="openneuro_ds002336_xp1_inscanner_eeg_tr_epoch_i16"
WORK="$DATA_ROOT/logs/$DATASET_ID/discover"
BASE_URL="https://s3.amazonaws.com/openneuro.org"
mkdir -p "$WORK"

for n in 101 102 103 104 105 106 107 108 109 110; do
  sub="sub-xp$n"
  curl -fsS --max-time 60 -o "$WORK/$sub.versions.xml" "$BASE_URL?versions&prefix=ds002336/$sub/eeg/"
done

python3 -I - "$WORK" > "$WORK/objects.tsv" <<'EOF'
import re, sys, pathlib
work = pathlib.Path(sys.argv[1])
pat = re.compile(r"<Version><Key>(.*?)</Key><VersionId>(.*?)</VersionId><IsLatest>true</IsLatest>"
                 r"<LastModified>.*?</LastModified><ETag>&quot;(.*?)&quot;</ETag><Size>(\d+)</Size>")
for xml in sorted(work.glob("*.versions.xml")):
    text = xml.read_text()
    assert "<IsTruncated>false</IsTruncated>" in text, xml
    for key, version, etag, size in pat.findall(text):
        if "_task-eegfmriNF_eeg." in key:
            assert "-" not in etag, f"multipart ETag {key}"
            print(f"{key}\t{version}\t{etag}\t{size}")
EOF

while IFS=$'\t' read -r key version etag size; do
  [[ "$key" == *.vmrk ]] || continue
  curl -fsS --max-time 60 -o "$WORK/$(basename "$key")" "$BASE_URL/$key?versionId=$version" < /dev/null
done < "$WORK/objects.tsv"

python3 -I - "$WORK" > "$WORK/../selection.discovered.tsv" <<'EOF'
import re, sys, pathlib
work = pathlib.Path(sys.argv[1])
rows = {}
for line in (work / "objects.tsv").read_text().splitlines():
    key, version, etag, size = line.split("\t")
    sub = key.split("/")[1]
    rows.setdefault(sub, {})[key.rsplit(".", 1)[1]] = (version, size, etag)
cols = ["subject", "task", "eeg_version", "eeg_size", "eeg_md5", "vhdr_version", "vhdr_size", "vhdr_md5",
        "vmrk_version", "vmrk_size", "vmrk_md5", "n_frames", "r128_count", "first_r128_point", "last_r128_point"]
print("\t".join(cols))
for sub in sorted(rows):
    r = rows[sub]
    text = (work / f"{sub}_task-eegfmriNF_eeg.vmrk").read_text(encoding="utf-8")
    pts = [int(p) for p in re.findall(r"^Mk\d+=Response,R128,(\d+),1,0", text, re.M)]
    assert all(b - a == 10000 for a, b in zip(pts, pts[1:])), sub
    n_frames = int(r["eeg"][1]) // 128
    print("\t".join([sub, "eegfmriNF", *r["eeg"], *r["vhdr"], *r["vmrk"], str(n_frames), str(len(pts)), str(pts[0]), str(pts[-1])]))
EOF

if diff -u "$RECIPE_DIR/selection.tsv" "$WORK/../selection.discovered.tsv"; then
  echo "selection.tsv reproduced exactly"
else
  echo "selection.tsv differs from the bucket (see diff above)" >&2
  exit 1
fi
