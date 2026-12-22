#!/usr/bin/env bash
# Documents how pinned_repos.tsv was resolved (author-time metadata probe only).
# Not part of download/build/verify. Writes into $OUT_DIR (default: a temp dir)
# and never touches .data/.
#
# 1. Page the HF model listing for author=Helsinki-NLP (full=true, cardData=true).
# 2. Keep repos named opus-mt-* but NOT opus-mt-tc-* (Tatoeba-Challenge generation),
#    not opus-mt-synthetic-* (separate synthetic-data generation, LFS-stored), not gated, not private, cardData.license exactly apache-2.0 or cc-by-4.0,
#    and listing a source.spm sibling.
# 3. For each, query /api/models/<id>/tree/<sha> at the pinned commit sha to get
#    the source.spm size and git blob oid (source.spm is a plain git blob, not LFS).
# 4. Dedupe by git blob oid (first repo id in sort order keeps it), sort by repo id,
#    and keep every 3rd row (rows 0,3,6,...) as the bounded subset.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${OUT_DIR:-$(mktemp -d /tmp/opus_mt_spm_discover.XXXXXX)}"
mkdir -p "$OUT_DIR/tree"
UA="openzl-public-datasets-opus-mt-spm/1.0"
cd "$OUT_DIR"

url="https://huggingface.co/api/models?author=Helsinki-NLP&limit=1000&full=true&cardData=true"
page=0
while [ -n "$url" ]; do
  page=$((page + 1))
  curl -fsS --max-time 180 --retry 5 --retry-delay 3 -A "$UA" -D "hdr.$page.txt" -o "page.$page.json" "$url"
  url="$(grep -i '^link:' "hdr.$page.txt" | sed -n 's/.*<\([^>]*\)>; *rel="next".*/\1/p' | tr -d '\r' || true)"
done
echo "listing_pages=$page"

python3 -I - "$OUT_DIR" <<'PY' > candidates.tsv
import json, sys, glob, os
out = sys.argv[1]
rows = []
for p in sorted(glob.glob(os.path.join(out, "page.*.json"))):
    rows += json.load(open(p))
seen = set()
for m in sorted(rows, key=lambda m: m["id"]):
    rid = m["id"]
    if rid in seen:
        continue
    seen.add(rid)
    name = rid.split("/", 1)[1]
    if not name.startswith("opus-mt-") or name.startswith(("opus-mt-tc-", "opus-mt-synthetic-")):
        continue
    if m.get("gated") or m.get("private"):
        continue
    lic = (m.get("cardData") or {}).get("license")
    if lic not in ("apache-2.0", "cc-by-4.0"):
        continue
    if "source.spm" not in [s["rfilename"] for s in m.get("siblings", [])]:
        continue
    print(f"{rid}\t{m['sha']}\t{lic}")
PY
echo "eligible_repos=$(wc -l < candidates.tsv)"

fetch_tree() {
  local rid="$1" sha="$2"
  local f="tree/${rid//\//__}.$sha.json"
  [ -s "$f" ] || curl -fsS --max-time 60 --retry 5 --retry-delay 3 -A "$UA" -o "$f" \
    "https://huggingface.co/api/models/$rid/tree/$sha"
}
export -f fetch_tree
export UA
cut -f1,2 candidates.tsv | xargs -P 6 -n 2 bash -c 'fetch_tree "$0" "$1"'

python3 -I - "$OUT_DIR" <<'PY'
import json, sys, os
out = sys.argv[1]
full = []
for line in open(os.path.join(out, "candidates.tsv")):
    rid, sha, lic = line.rstrip("\n").split("\t")
    tree = json.load(open(os.path.join(out, "tree", rid.replace("/", "__") + f".{sha}.json")))
    ent = [e for e in tree if e.get("path") == "source.spm"]
    if len(ent) != 1 or "lfs" in ent[0]:
        print(f"skip {rid}: source.spm entry {ent}", file=sys.stderr)
        continue
    full.append((rid, sha, lic, ent[0]["size"], ent[0]["oid"]))
by_oid = {}
uniq = []
dups = 0
for r in full:
    if r[4] in by_oid:
        dups += 1
        continue
    by_oid[r[4]] = r[0]
    uniq.append(r)
subset = uniq[0::3]
with open(os.path.join(out, "pinned_repos.tsv"), "w") as f:
    f.write("repo_id\trevision\tlicense\tsource_spm_bytes\tsource_spm_git_blob_sha1\n")
    for r in subset:
        f.write("\t".join(map(str, r)) + "\n")
print(f"with_source_spm={len(full)} duplicate_blobs={dups} unique={len(uniq)} subset={len(subset)} "
      f"subset_bytes={sum(r[3] for r in subset)}")
PY
echo "wrote $OUT_DIR/pinned_repos.tsv (copy to $RECIPE_DIR/pinned_repos.tsv when re-pinning)"
