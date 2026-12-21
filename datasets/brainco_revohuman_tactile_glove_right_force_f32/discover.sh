#!/usr/bin/env bash
# Documents how episodes.tsv was resolved (author-time, not part of the
# download/build path). Requires network; writes scratch to $WORK.
#
#   1. Fetch the HF tree listing of the pinned revision (?blobs=true).
#   2. Per task folder (99), sort the episode MCAPs by (LFS size, path) and
#      take the lower-median element: index (n-1)//2. File size tracks episode
#      duration (video dominates the bytes), so this is a median-duration
#      episode chosen without opening any file.
#   3. For each selected MCAP: range-GET the tail, parse the footer, range-GET
#      [summary_start, EOF), verify the footer summary CRC, and record the
#      summary sha256, the tactile_right channel, its Statistics message
#      count and the chunk bytes that carry it.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REV="f7fb36d40e621c621c76dab4bfc1b633e756ac17"
REPO="BrainCoTech/BrainCo-CoMaR-RevoHuman"
BASE="https://huggingface.co/datasets/$REPO/resolve/$REV"
WORK="${WORK:-/tmp/autocollect/brainco_revohuman_tactile_glove_right_force_f32/discover}"
mkdir -p "$WORK/summaries"

curl -fsSL --retry 5 -o "$WORK/api.json" \
  "https://huggingface.co/api/datasets/$REPO/revision/$REV?blobs=true"

python3 -I -B - "$WORK/api.json" "$WORK/selected.tsv" <<'PY'
import json, sys, collections
d = json.load(open(sys.argv[1]))
assert d["sha"] == "f7fb36d40e621c621c76dab4bfc1b633e756ac17"
files = {s["rfilename"]: s for s in d["siblings"]}
by_task = collections.defaultdict(list)
for name, s in files.items():
    parts = name.split("/")
    if len(parts) == 4 and parts[0] == "revohuman" and name.endswith(".mcap"):
        by_task[parts[1]].append(s)
with open(sys.argv[2], "w") as out:
    for task in sorted(by_task):
        eps = sorted(by_task[task], key=lambda s: (s["lfs"]["size"], s["rfilename"]))
        k = (len(eps) - 1) // 2
        s = eps[k]
        jname = s["rfilename"][:-5] + ".json"
        j = files[jname]
        out.write("\t".join(map(str, [task, s["rfilename"].split("/")[2], len(eps), k,
                                      s["rfilename"], s["lfs"]["size"], s["lfs"]["sha256"],
                                      jname, j["size"], j["blobId"]])) + "\n")
print("tasks", len(by_task), "episodes", sum(map(len, by_task.values())))
PY

: > "$WORK/summary_rows.tsv"
while IFS=$'\t' read -r task ep n k path size sha jpath jsize jblob; do
  tail_f="$WORK/summaries/$task.tail"
  sum_f="$WORK/summaries/$task.summary"
  curl -fsSL --retry 5 -r "$((size - 64))-$((size - 1))" -o "$tail_f" "$BASE/$path"
  start="$(python3 -I -B -c 'import struct,sys; b=open(sys.argv[1],"rb").read(); assert b[-8:]==b"\x89MCAP0\r\n"; print(struct.unpack_from("<Q",b,len(b)-37+9)[0])' "$tail_f")"
  if [ ! -s "$sum_f" ] || [ "$(wc -c < "$sum_f")" != "$((size - start))" ]; then
    curl -fsSL --retry 5 -r "$start-$((size - 1))" -o "$sum_f" "$BASE/$path"
  fi
  printf '%s\t%s\n' "$task" "$start" >> "$WORK/summary_rows.tsv"
done < "$WORK/selected.tsv"

python3 -I -B - "$HERE/scripts" "$WORK" "$HERE/episodes.tsv" <<'PY'
import hashlib, sys
sys.path.insert(0, sys.argv[1])
import revohuman_mcap as m
work, out_path = sys.argv[2], sys.argv[3]
starts = dict(l.rstrip("\n").split("\t") for l in open(f"{work}/summary_rows.tsv"))
cols = ["task", "episode", "task_episode_count", "median_rank", "mcap_path", "mcap_size",
        "mcap_lfs_sha256", "json_path", "json_size", "json_git_blob_sha1", "summary_start",
        "summary_size", "summary_sha256", "tactile_right_channel_id",
        "tactile_right_messages", "tactile_chunk_count", "tactile_chunk_bytes",
        "message_end_time_ns"]
rows = []
for line in open(f"{work}/selected.tsv"):
    task, ep, n, k, path, size, sha, jpath, jsize, jblob = line.rstrip("\n").split("\t")
    b = open(f"{work}/summaries/{task}.summary", "rb").read()
    s = m.parse_summary(b)
    assert s["summary_start"] == int(starts[task]) and len(b) == int(size) - s["summary_start"]
    cid = m.find_channel(s, "/revohuman/pair/tactile_right")
    ch = m.chunks_for_channel(s, cid)
    assert all(c["compression"] == "zstd" for c in ch), task
    rows.append([task, ep.replace(".mcap", ""), n, k, path, size, sha, jpath, jsize, jblob,
                 s["summary_start"], len(b), hashlib.sha256(b).hexdigest(), cid,
                 s["statistics"]["channel_message_counts"][cid], len(ch),
                 sum(c["chunk_length"] for c in ch), s["statistics"]["message_end_time"]])
with open(out_path, "w") as f:
    f.write("\t".join(cols) + "\n")
    for r in rows:
        f.write("\t".join(map(str, r)) + "\n")
print("episodes", len(rows),
      "tactile_right_frames", sum(r[14] for r in rows),
      "chunk_bytes", sum(r[16] for r in rows),
      "summary_bytes", sum(r[11] for r in rows))
PY
