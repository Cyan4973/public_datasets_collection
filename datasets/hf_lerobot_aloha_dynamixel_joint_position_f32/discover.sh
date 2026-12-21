#!/usr/bin/env bash
# Documentation / maintenance helper (NOT run by download/build/verify).
#
# Re-resolves the real-robot ALOHA datasets of the `lerobot` Hugging Face
# organisation and prints candidate repos.tsv / parts.tsv rows (pinned commit,
# license, sizes, Git-LFS sha256 of the data and episodes parquet files, sha256
# of the small metadata files) to stdout. Small metadata requests only; data
# parquets are never fetched here.
#
# Selection rule: lerobot/aloha_* minus aloha_sim_* (simulation) and *_image
# (image-only re-exports). aloha_static_thread_velcro is then excluded by hand:
# all 49 of its episodes are byte-identical (12 arm-joint payload sha256) to
# episodes of aloha_static_tape (reordered), and its meta/stats.json mins and
# means match tape's (probe 2026-12-21).
#
# Usage: bash discover.sh /tmp/some/workdir > /tmp/some/workdir/tables.txt
set -euo pipefail
WORK="${1:?usage: discover.sh WORKDIR}"
mkdir -p "$WORK"
UA="openzl-public-datasets-lerobot-aloha/1.0"
c() { curl --fail --silent --show-error --location --max-time 120 --user-agent "$UA" "$@"; }

c "https://huggingface.co/api/datasets?author=lerobot&search=aloha&limit=200&full=true" -o "$WORK/list.json"
python3 -I - "$WORK/list.json" > "$WORK/repos.txt" <<'PY'
import json, sys
for r in json.load(open(sys.argv[1], encoding="utf-8")):
    i = r["id"]
    if not i.startswith("lerobot/aloha_") or "_sim_" in i or i.endswith("_image"):
        continue
    if i == "lerobot/aloha_static_thread_velcro":
        continue
    print(i, r["sha"])
PY
while read -r repo sha; do
  n="${repo#lerobot/}"
  d="$WORK/$n"
  mkdir -p "$d/meta"
  c "https://huggingface.co/api/datasets/$repo/tree/$sha?recursive=true" -o "$d/tree.json"
  c "https://huggingface.co/api/datasets/$repo/revision/$sha" -o "$d/api.json"
  for rel in meta/info.json meta/stats.json README.md; do
    c "https://huggingface.co/datasets/$repo/resolve/$sha/$rel" -o "$d/$rel"
  done
done < "$WORK/repos.txt"

python3 -I - "$WORK" <<'PY'
import hashlib, json, os, sys
work = sys.argv[1]
repos = [l.split() for l in open(os.path.join(work, "repos.txt"), encoding="utf-8") if l.strip()]
repos.sort(key=lambda r: (0 if "_static_" in r[0] else 1, r[0]))
print("# repos.tsv")
for repo, sha in repos:
    n = repo.split("/", 1)[1]
    d = os.path.join(work, n)
    info = json.load(open(os.path.join(d, "meta/info.json"), encoding="utf-8"))
    api = json.load(open(os.path.join(d, "api.json"), encoding="utf-8"))
    tree = {x["path"]: x for x in json.load(open(os.path.join(d, "tree.json"), encoding="utf-8")) if x["type"] == "file"}
    ep = tree["meta/episodes/chunk-000/file-000.parquet"]
    def sh(rel):
        b = open(os.path.join(d, rel), "rb").read()
        return hashlib.sha256(b).hexdigest(), len(b)
    i_sha, i_b = sh("meta/info.json")
    s_sha, s_b = sh("meta/stats.json")
    r_sha, r_b = sh("README.md")
    setup = "static" if "_static_" in n else "mobile"
    eff = "yes" if "observation.effort" in info["features"] else "no"
    print("\t".join(map(str, [n, repo, sha, setup, api["cardData"]["license"], info["total_episodes"],
                              info["total_frames"], eff, i_sha, i_b, s_sha, s_b, r_sha, r_b,
                              ep["lfs"]["oid"], ep["size"]])))
print("# parts.tsv")
for repo, sha in repos:
    n = repo.split("/", 1)[1]
    d = os.path.join(work, n)
    info = json.load(open(os.path.join(d, "meta/info.json"), encoding="utf-8"))
    tree = [x for x in json.load(open(os.path.join(d, "tree.json"), encoding="utf-8"))
            if x["type"] == "file" and x["path"].startswith("data/")]
    for x in tree:
        print("\t".join(map(str, [n, x["path"], x["size"], x["lfs"]["oid"], info["total_frames"]])))
PY
