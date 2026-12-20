"""Select candidate objects from the pinned Objaverse metadata shards.

Usage: select_candidates.py <shards.tsv> <metadata_dir> <out_candidates.tsv>

Keeps objects whose metadata 'license' is literally 'by' (CC BY 4.0) or 'cc0'
(CC0 1.0), whose animationCount > 0 (a rig is only present on animated
Sketchfab models) and which are not age-restricted. Output is sorted by shard,
then uid. The metadata shard 000-NNN lists exactly the objects stored under
glbs/000-NNN/ on the Hugging Face repository.
"""
import gzip
import json
import re
import sys

KEEP_LICENSES = ("by", "cc0")
# Modern Sketchfab uids are 32 hex chars; a few legacy objects (about 2 per
# shard) carry 26-27 char base62 uids. Both resolve under glbs/000-NNN/.
UID_RE = re.compile(r"^(?:[0-9a-f]{32}|[0-9A-Za-z]{20,31})$")


def main():
    shards_tsv, meta_dir, out = sys.argv[1:4]
    shards = [l.split("\t")[0] for l in open(shards_tsv).read().splitlines()[1:] if l.strip()]
    rows = []
    stats = {}
    for shard in shards:
        with gzip.open(f"{meta_dir}/{shard}.json.gz", "rb") as fh:
            meta = json.load(fh)
        if not isinstance(meta, dict) or len(meta) < 1000:
            raise SystemExit(f"{shard}: metadata is not a uid->object mapping of expected size")
        n = 0
        for uid in sorted(meta):
            obj = meta[uid]
            if not UID_RE.match(uid) or obj.get("uid") != uid:
                raise SystemExit(f"{shard}: malformed uid entry {uid!r}")
            lic = obj.get("license")
            if lic is None:
                raise SystemExit(f"{shard}/{uid}: missing license field")
            if lic not in KEEP_LICENSES:
                continue
            if not (obj.get("animationCount") or 0) > 0:
                continue
            if obj.get("isAgeRestricted") is not False:
                continue
            rows.append((shard, uid, lic, int(obj["animationCount"]), int(obj.get("vertexCount") or 0)))
            n += 1
        stats[shard] = (len(meta), n)
    with open(out + ".part", "w") as fh:
        fh.write("shard\tuid\tlicense\tanimation_count\tvertex_count\n")
        for r in rows:
            fh.write("\t".join(map(str, r)) + "\n")
    import os
    os.replace(out + ".part", out)
    for shard, (tot, n) in stats.items():
        print(f"{shard}: {tot} objects, {n} candidates (license by/cc0, animated, not age-restricted)")
    print(f"candidates: {len(rows)}")


if __name__ == "__main__":
    main()
