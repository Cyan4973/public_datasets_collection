"""Turn the tree-API listings fetched by discover.sh into pins.tsv."""
import hashlib
import json
import os
import re
import sys

VIEWS = ["A0", "A60", "A120", "A180", "A240", "A300"]
FRAMES = [0, 25, 43]  # pinned frame set, identical for every viewpoint
N_FRAMES = 52


def main(work, out):
    objects = [l.strip() for l in open(os.path.join(work, "objects.txt")) if l.strip()]
    if len(objects) != 50:
        raise SystemExit(f"expected 50 objects, found {len(objects)}")
    rows = []
    stats = {}
    for obj in sorted(objects):
        entries = json.load(open(os.path.join(work, obj + ".json")))
        files = {e["path"]: e for e in entries if e["type"] == "file"}
        dirs = sorted(e["path"].split("/")[-1] for e in entries
                      if e["type"] == "directory" and e["path"].count("/") == 2)
        if sorted(dirs) != sorted(VIEWS):
            raise SystemExit(f"{obj}: viewpoints {dirs}")
        for v in VIEWS:
            pref = f"fpp_synthetic_dataset/{obj}/{v}/"
            frames = sorted(int(m.group(1)) for p in files
                            for m in [re.fullmatch(re.escape(pref) + r"A_(\d+)\.png", p)] if m)
            if frames != list(range(N_FRAMES)):
                raise SystemExit(f"{obj}/{v}: frames {frames}")
            for k in FRAMES:
                e = files[f"{pref}A_{k}.png"]
                lfs = e.get("lfs") or {}
                if not lfs.get("oid") or lfs.get("size") != e["size"]:
                    raise SystemExit(f"{obj}/{v}/A_{k}: missing LFS metadata")
                rows.append((e["path"], e["size"], lfs["oid"]))
                stats[k] = stats.get(k, 0) + e["size"]
    card = open(os.path.join(work, "README.md"), "rb").read()
    rows.insert(0, ("README.md", len(card), hashlib.sha256(card).hexdigest()))
    with open(out, "w") as f:
        f.write("# repo_path\tsize_bytes\tsha256 (HF LFS oid / x-linked-etag; README.md: sha256 of blob)\n")
        for r in rows:
            f.write(f"{r[0]}\t{r[1]}\t{r[2]}\n")
    total = sum(r[1] for r in rows)
    print(f"pins={len(rows)} frames={len(rows) - 1} total_bytes={total}")
    for k in FRAMES:
        print(f"frame A_{k}: bytes={stats[k]}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
