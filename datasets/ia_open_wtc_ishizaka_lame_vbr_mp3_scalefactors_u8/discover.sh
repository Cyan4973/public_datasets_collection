#!/usr/bin/env bash
# Resolve sources.tsv from the Internet Archive /metadata files list of item
# bach-well-tempered-clavier-book-1: every file with format 'VBR MP3' and
# source 'derivative' (the archive's LAME derive of each 24-bit FLAC track),
# pinned with track number, URL-encoded download path, size, MD5 and SHA-1.
# Not run by download.sh; re-run only to re-pin (output is committed).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
curl -fsSL --max-time 120 --retry 5 -o "$TMP/meta.json" \
  "https://archive.org/metadata/bach-well-tempered-clavier-book-1"
python3 -I - "$TMP/meta.json" "$RECIPE_DIR/sources.tsv" <<'PY'
import json, sys, urllib.parse
d = json.load(open(sys.argv[1]))
rows = [f for f in d["files"] if f.get("format") == "VBR MP3" and f.get("source") == "derivative"]
rows.sort(key=lambda f: int(f["track"]))
assert [int(f["track"]) for f in rows] == list(range(1, 49)), "expected tracks 1..48"
with open(sys.argv[2], "w") as fh:
    fh.write("track\turl_path\tsize\tmd5\tsha1\toriginal\ttitle\n")
    for f in rows:
        assert f["name"].endswith(".mp3") and "\t" not in f["name"]
        fh.write("\t".join([f"{int(f['track']):02d}", urllib.parse.quote(f["name"]), f["size"],
                            f["md5"], f["sha1"], urllib.parse.quote(f["original"]), f["title"]]) + "\n")
print(f"files={len(rows)} bytes={sum(int(f['size']) for f in rows)}")
PY
