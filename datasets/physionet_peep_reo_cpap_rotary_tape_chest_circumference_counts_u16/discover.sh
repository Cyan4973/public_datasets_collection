#!/usr/bin/env bash
# Documentation of how sources.tsv was resolved (not run by download/build).
# Lists the PhysioNet open bucket prefix anonymously, joins the 80
# PQ_rawData/Subject{N}_raw.csv sizes with SHA256SUMS.txt, and prints the
# table that sources.tsv pins. Writes only to a scratch directory.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://physionet-open.s3.amazonaws.com"
SCRATCH="${SCRATCH:-$(mktemp -d /tmp/peep_chest_discover.XXXXXX)}"
curl -fsS --max-time 60 -o "$SCRATCH/list.xml" "$BASE/?list-type=2&prefix=respiratory-dataset/1.0.0/"
curl -fsS --max-time 60 -o "$SCRATCH/SHA256SUMS.txt" "$BASE/respiratory-dataset/1.0.0/SHA256SUMS.txt"
grep -q '<IsTruncated>false</IsTruncated>' "$SCRATCH/list.xml" || { echo "listing truncated" >&2; exit 1; }
python3 -I - "$SCRATCH/list.xml" "$SCRATCH/SHA256SUMS.txt" <<'EOF'
import re, sys
xml = open(sys.argv[1], encoding="utf-8").read()
sums = dict((p.strip(), h) for h, p in (l.split(None, 1) for l in open(sys.argv[2], encoding="utf-8")))
items = re.findall(r"<Key>respiratory-dataset/1\.0\.0/PQ_rawData/(Subject(\d+)_raw\.csv)</Key>.*?<Size>(\d+)</Size>", xml)
rows = sorted((int(n), fn, int(size)) for fn, n, size in items)
assert [r[0] for r in rows] == list(range(1, 81)), "expected subjects 1..80"
print("subject\tfilename\tsize_bytes\tsha256")
for n, fn, size in rows:
    print(f"{n}\t{fn}\t{size}\t{sums['PQ_rawData/' + fn]}")
EOF
