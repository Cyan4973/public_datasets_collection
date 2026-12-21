#!/usr/bin/env bash
# Documents how scripts/shards.tsv was resolved (run once at authoring time;
# not part of download/build/verify). Lists cluster1_16TB/ and cluster2_16TB/
# through the anonymous GCS JSON API and pins, for every other day
# 2024-01-15..2024-03-15 (31 days), one whole upstream CSV shard per cluster:
# shard index 10 + 20*(k mod 5) for the k-th selected day (k = 0..30), so the
# selected shards rotate through the 00010/00030/00050/00070/00090 slices of
# the day (roughly 02h, 07h, 12h, 17h, 22h UTC). Size, base64 md5Hash and
# generation of each object come from the listing.
#   usage: bash discover.sh <scratch_dir> <output_tsv>
set -euo pipefail
SCRATCH="${1:?scratch dir}"
OUT="${2:?output tsv}"
mkdir -p "$SCRATCH"
API="https://storage.googleapis.com/storage/v1/b/thesios-io-traces/o"
for c in cluster1_16TB cluster2_16TB; do
  tok=""; i=0
  while :; do
    url="$API?prefix=$c/&maxResults=1000&fields=nextPageToken,items(name,size,md5Hash,generation,storageClass)"
    [[ -n "$tok" ]] && url="$url&pageToken=$tok"
    curl -fsS --max-time 120 --retry 5 "$url" -o "$SCRATCH/list_${c}_$i.json"
    tok=$(python3 -I -c "import json,sys;print(json.load(open(sys.argv[1])).get('nextPageToken',''))" "$SCRATCH/list_${c}_$i.json")
    i=$((i + 1))
    [[ -z "$tok" ]] && break
  done
done
python3 -I - "$SCRATCH" "$OUT" <<'PY'
import datetime, glob, json, os, sys
scratch, out = sys.argv[1], sys.argv[2]
objs = {}
for f in sorted(glob.glob(os.path.join(scratch, "list_*.json"))):
    for it in json.load(open(f)).get("items", []):
        objs[it["name"]] = it
d0 = datetime.date(2024, 1, 15)
days = [d0 + datetime.timedelta(days=i) for i in range(0, 61, 2)]
assert len(days) == 31 and days[-1] == datetime.date(2024, 3, 15)
rows = []
for k, day in enumerate(days):
    shard = 10 + 20 * (k % 5)
    for c in ("cluster1_16TB", "cluster2_16TB"):
        name = f"{c}/{day:%Y%m%d}/data-{shard:05d}-of-00100"
        it = objs[name]
        assert it["storageClass"] == "NEARLINE"
        rows.append((c, f"{day:%Y%m%d}", f"{shard:05d}", name, it["size"], it["md5Hash"], it["generation"]))
with open(out, "w") as fh:
    fh.write("cluster\tday\tshard\tobject\tsize_bytes\tmd5_b64\tgeneration\n")
    for r in rows:
        fh.write("\t".join(r) + "\n")
print(f"shards={len(rows)} bytes={sum(int(r[4]) for r in rows)}")
PY
