#!/usr/bin/env bash
# Documents how sources.tsv was resolved. Not part of the download/build path.
#
# Lists data/train and data/test of the Hugging Face dataset
# DreamyWanderer/MusicNet at the pinned commit through the public tree API,
# keeps only the *.csv label files (the .wav audio is never fetched), and
# writes one row per label file with its byte size and git blob SHA-1 (the
# files are plain git objects, not LFS, so the tree API "oid" is the git blob
# id: sha1("blob <size>\0" + content)). The size of the matching .wav is
# recorded too, as an upper bound on the recording length used by verify.sh.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REV="15078b3037afe83bdcacb9cea14232e4debffd2b"
API="https://huggingface.co/api/datasets/DreamyWanderer/MusicNet/tree/$REV/data"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

for split in train test; do
  curl --fail --silent --show-error --location --max-time 120 \
    --output "$TMP/tree_$split.json" "$API/$split"
done

python3 -I - "$TMP" "$RECIPE_DIR/sources.tsv" <<'PY'
import json
import sys
from pathlib import Path

tmp, out = Path(sys.argv[1]), Path(sys.argv[2])
rows = []
for split in ("train", "test"):
    entries = json.loads((tmp / f"tree_{split}.json").read_text())
    by_name = {e["path"].rsplit("/", 1)[1]: e for e in entries if e["type"] == "file"}
    for name, e in by_name.items():
        if not name.endswith(".csv"):
            continue
        if "lfs" in e:
            raise SystemExit(f"unexpected LFS label file {e['path']}")
        mid = name[:-4]
        wav = by_name.get(mid + ".wav")
        if wav is None:
            raise SystemExit(f"no matching wav for {e['path']}")
        rows.append((split, int(mid), e["path"], e["size"], e["oid"], wav["size"]))
rows.sort(key=lambda r: (0 if r[0] == "train" else 1, r[1]))
with out.open("w") as fh:
    fh.write("split\tmusicnet_id\tpath\tsize_bytes\tgit_blob_sha1\twav_size_bytes\n")
    for r in rows:
        fh.write("\t".join(str(x) for x in r) + "\n")
print(f"files={len(rows)} train={sum(r[0]=='train' for r in rows)} "
      f"test={sum(r[0]=='test' for r in rows)} csv_bytes={sum(r[3] for r in rows)}")
PY
