#!/usr/bin/env bash
# Documentation of how scripts/pinned_files.tsv was resolved (not run by the
# pipeline). Fetches the uploader's item list and every item's metadata
# (~82 small JSON documents) into a scratch directory, groups .w64/.wav files
# by byte rate, and prints the smallest-first float32/192 kHz chapters of the
# 2024-2026 items with the cumulative size against the 1 GB cap.
# Header fields (fmt tag/channels/rate/bits, data offset/length) were then
# confirmed for each selected file with 1 KiB head and tail range GETs.
set -euo pipefail

OUT="${1:-${TMPDIR:-/tmp}/librivox_hires_discover}"
mkdir -p "$OUT/meta"
SEARCH='https://archive.org/advancedsearch.php?q=uploader%3A%22edwards.geoffrey%40gmail.com%22+AND+mediatype%3Aaudio&fl[]=identifier&fl[]=publicdate&rows=400&output=json'
curl -fsSL --max-time 120 "$SEARCH" -o "$OUT/search.json"
python3 -I -c 'import json,sys; [print(d["identifier"]) for d in json.load(open(sys.argv[1]))["response"]["docs"]]' \
  "$OUT/search.json" > "$OUT/ids.txt"
while read -r id; do
  [ -s "$OUT/meta/$id.json" ] || curl -fsSL --max-time 120 "https://archive.org/metadata/$id" -o "$OUT/meta/$id.json"
done < "$OUT/ids.txt"

python3 -I - "$OUT" <<'PY'
import glob, json, sys
out = sys.argv[1]
rows = []
for path in sorted(glob.glob(f"{out}/meta/*.json")):
    doc = json.load(open(path))
    md = doc["metadata"]
    for f in doc.get("files", []):
        if f["name"].lower().endswith((".w64", ".wav")) and float(f.get("length") or 0) > 0:
            size, length = int(f["size"]), float(f["length"])
            rows.append((md["identifier"], md.get("publicdate", "")[:10], f["name"], size, size / length, f.get("md5")))
print(f"audio_files={len(rows)}")
for label, lo, hi in (("float32_or_int32_mono_192k", 760000, 776000), ("int24_mono_192k", 570000, 582000), ("int16_mono_44k1", 86000, 90500)):
    print(label, sum(lo < r[4] < hi for r in rows))
chosen = sorted((r for r in rows if 760000 < r[4] < 776000 and r[1] >= "2024"), key=lambda r: r[3])
print("2024-2026 float items:", sorted({r[0] for r in chosen}))
total = 0
for r in chosen[:10]:
    total += r[3]
    print(f"{r[0]:16s} {r[2]:34s} {r[3]:>11d} cumulative={total:>11d} {'KEEP' if total <= 1_000_000_000 else 'over cap'} md5={r[5]}")
PY
