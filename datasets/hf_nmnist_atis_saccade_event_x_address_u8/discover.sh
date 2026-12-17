#!/usr/bin/env bash
# Re-derive files.tsv (the pinned N-MNIST Test-split file inventory) from the
# Hugging Face tree API at the pinned revision.
#
# Walks tree/<rev>/Test%2F<d> for d = 0..9, following any `Link: <...>;
# rel="next"` cursor (the API returns up to 1000 entries per page), and prints
# one row per *.bin file: path, size (bytes), LFS sha256. Only JSON listings
# are fetched (~10-20 small requests), no payload.
#
# Usage: bash discover.sh > files.tsv.new   (then diff against files.tsv)
set -euo pipefail

REV="e3258ce36600068ff896b6df5a177d20d38d5163"
API="https://huggingface.co/api/datasets/Blackrose900/N-MNIST/tree/$REV"
CURL=(curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors
  --connect-timeout 30 --max-time 120 --user-agent "openzl-public-datasets-nmnist/1.0")
TMP="$(mktemp -d /tmp/nmnist_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

printf 'path\tsize\tsha256\n'
for d in 0 1 2 3 4 5 6 7 8 9; do
  url="$API/Test%2F$d"
  page=0
  while [ -n "$url" ]; do
    page=$((page + 1))
    "${CURL[@]}" --dump-header "$TMP/h" --output "$TMP/p_${d}_${page}.json" "$url"
    url="$(tr -d '\r' < "$TMP/h" | sed -n 's/^[Ll]ink: .*<\([^>]*\)>; *rel="next".*$/\1/p' | tail -1)"
  done
  python3 -I - "$d" "$TMP"/p_"${d}"_*.json <<'PY'
import json, re, sys
digit = sys.argv[1]
rows = []
for fn in sys.argv[2:]:
    for e in json.load(open(fn)):
        if e.get("type") != "file":
            continue
        p = e["path"]
        if not re.fullmatch(rf"Test/{digit}/\d{{5}}\.bin", p):
            if not p.endswith(".DS_Store"):
                print(f"skip unexpected entry {p}", file=sys.stderr)
            continue
        lfs = e.get("lfs") or {}
        sha = lfs.get("oid", "")
        if not re.fullmatch(r"[0-9a-f]{64}", sha) or int(lfs.get("size", -1)) != int(e["size"]):
            raise SystemExit(f"FATAL: missing/inconsistent LFS pointer for {p}")
        rows.append((p, int(e["size"]), sha))
rows.sort()
if len(rows) != len({r[0] for r in rows}):
    raise SystemExit("FATAL: duplicate paths in listing")
for p, s, h in rows:
    print(f"{p}\t{s}\t{h}")
print(f"digit {digit}: {len(rows)} files", file=sys.stderr)
PY
done
